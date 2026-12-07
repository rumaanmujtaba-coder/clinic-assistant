# clinic-asr image (ADR 0025). Built OFFLINE from local images only:
#   docker build -f deploy/speech/asr.Dockerfile -t clinic-asr:0.1 deploy/speech
# Base: clinic-vllm:0.27.1 (torch 2.13 + transformers 5.15 + fastapi/uvicorn/websockets; ADR 0001).
# Adds only silero-vad 5.1.2 (MIT, pure Python + packaged TorchScript model), copied from the
# Phase 0 spike image, where it was installed from PyPI at its pinned version. No G2P / espeak-ng
# here: the GPL chain exists only in clinic-tts (docs/licences.md).
FROM clinic-spike:0.1 AS spike
FROM clinic-vllm:0.27.1
COPY --from=spike /usr/local/lib/python3.12/dist-packages/silero_vad /usr/local/lib/python3.12/dist-packages/silero_vad
COPY --from=spike /usr/local/lib/python3.12/dist-packages/silero_vad-5.1.2.dist-info /usr/local/lib/python3.12/dist-packages/silero_vad-5.1.2.dist-info
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/clinic/app PYTHONDONTWRITEBYTECODE=1
WORKDIR /opt/clinic/app
ENTRYPOINT []
