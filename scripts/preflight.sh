#!/usr/bin/env bash
# Lyra preflight (D-18: Lyra owns the GPU). Refuses to start when another process holds more
# than PREFLIGHT_MAX_FOREIGN_VRAM_MB of VRAM or when free VRAM is below PREFLIGHT_MIN_FREE_MB.
# FORCE=1 overrides. Profile H (API brain) needs ~4.6 GB, the local end state ~5.7 GB.
set -euo pipefail
MAX_FOREIGN="${PREFLIGHT_MAX_FOREIGN_VRAM_MB:-300}"
MIN_FREE="${PREFLIGHT_MIN_FREE_MB:-4700}"

if ! command -v nvidia-smi >/dev/null 2>&1; then
  echo "preflight: nvidia-smi not found (no NVIDIA driver?)" >&2
  [ "${FORCE:-0}" = "1" ] && exit 0 || exit 2
fi

free_mb="$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -n1 | tr -d ' ')"
foreign="$(nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader,nounits 2>/dev/null \
  | awk -F', *' -v max="$MAX_FOREIGN" '$3+0 > max {printf "  pid %s %s %s MiB\n", $1, $2, $3}')"

fail=0
if [ -n "$foreign" ]; then
  echo "preflight: other GPU processes hold more than ${MAX_FOREIGN} MiB:" >&2
  echo "$foreign" >&2
  fail=1
fi
if [ "${free_mb:-0}" -lt "$MIN_FREE" ]; then
  echo "preflight: only ${free_mb} MiB VRAM free, need ${MIN_FREE} MiB" >&2
  fail=1
fi
if [ "$fail" = 1 ] && [ "${FORCE:-0}" != "1" ]; then
  echo "preflight: refusing to start (FORCE=1 overrides)" >&2
  exit 1
fi
echo "preflight ok: ${free_mb} MiB free"
