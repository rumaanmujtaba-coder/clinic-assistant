# clinic-tts image (ADR 0025). Built OFFLINE from local images only:
#   docker build -f deploy/speech/tts.Dockerfile -t clinic-tts:0.1 deploy/speech
# Base: the Phase 0 spike image clinic-spike:0.1 (eval/spikes/docker/Dockerfile: clinic-vllm:0.27.1
# + kokoro 0.9.4, misaki[en] 0.9.4, espeak-ng, spaCy en_core_web_sm, silero-vad, soundfile),
# frozen requirements in /opt/spike-requirements.lock. This image is the ONLY place the GPL-3.0
# G2P chain (espeak-ng, phonemizer-fork, espeakng-loader) exists; it runs in a separate child
# process (services/speech/g2p_worker.py), never in the server process. Pending owner/legal
# confirmation (docs/licences.md).
FROM clinic-spike:0.1
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/clinic/app PYTHONDONTWRITEBYTECODE=1
WORKDIR /opt/clinic/app
ENTRYPOINT []
