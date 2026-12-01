#!/usr/bin/env bash
# Run one spike job in the clinic-spike image, then exit.  DEV ONLY (Phase 0 Steps 0.4/0.5).
#
# Usage: run_gpu_job.sh CAP_GIB SCRIPT.py [args...]
#
# * Preflight (ADR 0002): refuses to start unless MemAvailable >= CAP + 6 GiB headroom.
# * The job reads SPIKE_CAP_GIB and calls torch.cuda.set_per_process_memory_fraction(CAP/total).
# * --network none, HF_HUB_OFFLINE=1, HF cache and audio mounted read-only.
set -euo pipefail
cap=$1 script=$2
shift 2
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
headroom=6
avail=$(awk '/MemAvailable/ {printf "%.2f", $2/1048576}' /proc/meminfo)
if ! python3 -c "import sys; sys.exit(0 if $avail >= $cap + $headroom else 1)"; then
  echo "PREFLIGHT FAIL: MemAvailable ${avail} GiB < cap ${cap} + headroom ${headroom} GiB"
  exit 3
fi
echo "preflight ok: MemAvailable ${avail} GiB; cap ${cap} GiB"
docker run --rm --gpus all --network none --shm-size 2g \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e HF_HUB_CACHE=/hf/hub -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
  -e SPIKE_CAP_GIB="$cap" -e ASR_PROMPT="${ASR_PROMPT:-}" \
  -v "$HOME/.cache/huggingface/hub:/hf/hub:ro" \
  -v "$here:/spikes" \
  -v "$root/datasets/spike_audio:/audio:ro" \
  --entrypoint python3 "${IMAGE:-clinic-spike:0.1}" "/spikes/$script" "$@"
echo "after job: MemAvailable $(awk '/MemAvailable/ {printf "%.2f", $2/1048576}' /proc/meminfo) GiB"
