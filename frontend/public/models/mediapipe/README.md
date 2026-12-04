# MediaPipe Perception Models (not tracked in git)

The browser perception Web Worker (`src/workers/perception.worker.ts`) loads
MediaPipe Face Landmarker and Pose Landmarker (lite) from `/models/mediapipe/`
so the app stays 100% offline with no CDN calls.

## Required files in this directory (`frontend/public/models/mediapipe/`)

1. **`face_landmarker.task`**
   - Source: Google MediaPipe Solutions — Face Landmarker (float16)
   - URL: `https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task`
2. **`pose_landmarker_lite.task`**
   - Source: Google MediaPipe Solutions — Pose Landmarker (lite, float16)
   - URL: `https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task`
3. **`wasm/`**
   - Copy from `frontend/node_modules/@mediapipe/tasks-vision/wasm/` so WASM
     binaries are served locally under `/models/mediapipe/wasm/`.

Example setup:
```bash
mkdir -p frontend/public/models/mediapipe/wasm
cp -r frontend/node_modules/@mediapipe/tasks-vision/wasm/* frontend/public/models/mediapipe/wasm/
curl -fsSL -o frontend/public/models/mediapipe/face_landmarker.task \
  https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task
curl -fsSL -o frontend/public/models/mediapipe/pose_landmarker_lite.task \
  https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task
```
