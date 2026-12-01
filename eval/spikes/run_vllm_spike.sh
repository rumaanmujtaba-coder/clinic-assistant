#!/usr/bin/env bash
# Run one vLLM-served model for a spike, then stop it.  DEV ONLY (Phase 0 Step 0.4).
#
# Usage: run_vllm_spike.sh NAME REPO REVISION CAP_GIB MAX_MODEL_LEN MAX_NUM_SEQS BENCH.py [bench args...]
#
# * Preflight (ADR 0002): refuses to start unless MemAvailable >= CAP + 6 GiB headroom.
# * --gpu-memory-utilization = CAP / 121.7 (vLLM takes a fraction of TOTAL device memory).
# * Container runs with --network none and HF_HUB_OFFLINE=1; the HF cache is mounted read-only.
#   The benchmark runs inside the same container (docker exec) against localhost.
# * The container is always stopped on exit (trap), and memory release is checked.
set -euo pipefail

name=$1 repo=$2 rev=$3 cap=$4 maxlen=$5 maxseqs=$6 bench=$7
shift 7
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
results="$here/results"
container="spike-$name"
headroom=6
total=121.7
extra_args=${EXTRA_VLLM_ARGS:-}
extra_docker=${EXTRA_DOCKER_ARGS:-}  # e.g. "-e VLLM_USE_DEEP_GEMM=0" (DeepGEMM FP8 fails on GB10)

mem_avail() { awk '/MemAvailable/ {printf "%.2f", $2/1048576}' /proc/meminfo; }
swap_used() { awk '/SwapTotal/ {t=$2} /SwapFree/ {f=$2} END {printf "%.2f", (t-f)/1048576}' /proc/meminfo; }

avail=$(mem_avail)
if ! python3 -c "import sys; sys.exit(0 if $avail >= $cap + $headroom else 1)"; then
  echo "PREFLIGHT FAIL: MemAvailable ${avail} GiB < cap ${cap} + headroom ${headroom} GiB"
  exit 3
fi
util=$(python3 -c "print(round($cap / $total, 4))")
echo "preflight ok: MemAvailable ${avail} GiB, swap used $(swap_used) GiB; util=${util}"

cleanup() {
  docker logs "$container" > "$results/$name.server.log" 2>&1 || true
  docker stop -t 30 "$container" > /dev/null 2>&1 || true
}
trap cleanup EXIT

pids_before=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader | sort)
avail_before=$(mem_avail)
swap_before=$(swap_used)
t0=$(date +%s.%N)
# shellcheck disable=SC2086
docker run -d --rm --name "$container" --gpus all --network none --shm-size 2g $extra_docker \
  -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 -e HF_DATASETS_OFFLINE=1 \
  -v "$HOME/.cache/huggingface/hub:/root/.cache/huggingface/hub:ro" \
  -v "$here:/spikes" -v "$root/datasets/spike_text:/data:ro" \
  clinic-vllm:0.27.1 \
  "$repo" --revision "$rev" --served-model-name spike \
  --gpu-memory-utilization "$util" --max-model-len "$maxlen" --max-num-seqs "$maxseqs" \
  --host 127.0.0.1 --port 8000 $extra_args > /dev/null

ready=0
for _ in $(seq 1 180); do
  if ! docker ps -q -f "name=^${container}$" | grep -q .; then
    echo "server exited during startup"; break
  fi
  if docker exec "$container" python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" 2> /dev/null; then
    ready=1; break
  fi
  sleep 5
done
t1=$(date +%s.%N)
if [ "$ready" != 1 ]; then
  echo "server not ready; last log lines:"; docker logs --tail 40 "$container" 2>&1 || true
  exit 4
fi

avail_loaded=$(mem_avail)
new_gpu_mib=$(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits \
  | awk -F', ' -v before="$pids_before" 'BEGIN {n=split(before, b, "\n"); for (i=1;i<=n;i++) seen[b[i]]=1} !($1 in seen) {s+=$2} END {print s+0}')
docker logs "$container" 2>&1 | grep -E "KV cache|Maximum concurrency|Model loading took|model weights took|memory profiling" | tail -6 > "$results/$name.kv.txt" || true

echo "server ready after $(python3 -c "print(round($t1 - $t0, 1))") s; new GPU allocation ${new_gpu_mib} MiB"
docker exec --user "$(id -u):$(id -g)" "$container" python3 "/spikes/$bench" --name "$name" "$@"

python3 - "$results/$name.server.json" <<EOF
import json, sys
json.dump({
    "name": "$name", "repo": "$repo", "revision": "$rev", "image": "clinic-vllm:0.27.1",
    "cap_gib": $cap, "gpu_memory_utilization": $util, "max_model_len": $maxlen,
    "max_num_seqs": $maxseqs, "extra_vllm_args": "$extra_args", "extra_docker_args": "$extra_docker",
    "startup_s": round($t1 - $t0, 1),
    "mem_available_gib": {"before": $avail_before, "loaded": $avail_loaded},
    "pool_taken_gib": round($avail_before - $avail_loaded, 2),
    "gpu_alloc_mib_new_processes": $new_gpu_mib,
    "swap_used_gib_before": $swap_before,
    "kv_log": open("$results/$name.kv.txt").read().splitlines(),
}, open(sys.argv[1], "w"), indent=1, ensure_ascii=False)
EOF
echo "stopping $container"
cleanup
trap - EXIT
sleep 5
echo "after stop: MemAvailable $(mem_avail) GiB (before start ${avail_before}), swap $(swap_used) GiB"
