#!/usr/bin/env bash
# clinic-llm / clinic-guard entrypoint (ADR 0002, ADR 0015). Runs inside clinic-vllm:0.27.1.
#
# 1. Preflight (H14-C2): refuse to start if MemAvailable < CLINIC_POOL_CAP_GIB + CLINIC_HEADROOM_GIB.
#    /proc/meminfo in the container is the host's (no lxcfs), i.e. the shared unified-memory pool.
# 2. Offline (H11-C2): refuse to start unless HF_HUB_OFFLINE=1 and TRANSFORMERS_OFFLINE=1.
# 3. Explicit cap (H14-C1): refuse to start without --gpu-memory-utilization in the arguments.
# 4. Start a background warm-up (warmup.py): it waits for /health, sends one request, and only
#    then writes the ready marker that the compose healthcheck requires.
# 5. exec vllm serve "$@" (PID 1 is vLLM, so docker stop reaches it directly).
#    Speech services (ADR 0025) set CLINIC_SERVER_MODULE instead: after the SAME checks, exec
#    `python3 -m $CLINIC_SERVER_MODULE "$@"`; the server applies the cap itself and writes the
#    ready marker after its own warm-up (no warmup.py).
set -euo pipefail

cap=${CLINIC_POOL_CAP_GIB:?CLINIC_POOL_CAP_GIB must be set (ADR 0002)}
headroom=${CLINIC_HEADROOM_GIB:-6}
rm -f /tmp/clinic-ready

if [ "${HF_HUB_OFFLINE:-}" != "1" ] || [ "${TRANSFORMERS_OFFLINE:-}" != "1" ]; then
  echo "clinic-preflight: REFUSED: HF_HUB_OFFLINE=1 and TRANSFORMERS_OFFLINE=1 are required (ADR 0003)" >&2
  exit 78
fi
# Standalone profile on a dedicated machine only (ADR 0017): a service that sets
# CLINIC_REQUIRE_DEDICATED=1 refuses unless the operator declares CLINIC_DEDICATED_HOST=1.
if [ "${CLINIC_REQUIRE_DEDICATED:-0}" = "1" ] && [ "${CLINIC_DEDICATED_HOST:-0}" != "1" ]; then
  echo "clinic-preflight: REFUSED: standalone profile needs a dedicated host (CLINIC_DEDICATED_HOST=1, ADR 0017)" >&2
  exit 78
fi
case " $* " in
  *" --gpu-memory-utilization "*) ;;
  *) echo "clinic-preflight: REFUSED: no --gpu-memory-utilization cap (ADR 0002)" >&2; exit 78 ;;
esac

avail_kib=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
need_kib=$(awk -v c="$cap" -v h="$headroom" 'BEGIN {printf "%d", (c + h) * 1048576}')
avail_gib=$(awk -v a="$avail_kib" 'BEGIN {printf "%.2f", a / 1048576}')
if [ "$avail_kib" -lt "$need_kib" ]; then
  echo "clinic-preflight: REFUSED: MemAvailable ${avail_gib} GiB < cap ${cap} + headroom ${headroom} GiB" >&2
  exit 75
fi
echo "clinic-preflight: ok: MemAvailable ${avail_gib} GiB >= cap ${cap} + headroom ${headroom} GiB"

case "${CLINIC_SERVER_MODULE:-}" in
  "") ;;
  services.speech.asr_server|services.speech.tts_server) exec python3 -m "$CLINIC_SERVER_MODULE" "$@" ;;
  *) echo "clinic-preflight: REFUSED: unknown CLINIC_SERVER_MODULE ${CLINIC_SERVER_MODULE}" >&2; exit 78 ;;
esac
python3 /opt/clinic/warmup.py &
exec vllm serve "$@"
