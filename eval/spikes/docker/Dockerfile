# Spike image for Phase 0 Steps 0.4/0.5 (DEV ONLY, never deployed).
# Base: the pinned vLLM image (ADR 0001) -> same torch/CUDA stack as serving.
# Adds: Kokoro TTS (+ misaki G2P, espeak-ng), Silero VAD, peft, onnxruntime, soundfile.
# Built once with network access; all spike runs use --network none / HF_HUB_OFFLINE=1.
FROM clinic-vllm:0.27.1

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends espeak-ng \
 && rm -rf /var/lib/apt/lists/*

RUN python3 -m pip install --no-cache-dir \
      "kokoro==0.9.4" "misaki[en]==0.9.4" "silero-vad==5.1.2" \
      "peft==0.22.0" "onnxruntime==1.32.0" soundfile

# misaki's English G2P loads this spaCy model; install it now so runs stay offline.
RUN python3 -m spacy download en_core_web_sm \
 && python3 -m pip freeze > /opt/spike-requirements.lock

ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 PYTHONUNBUFFERED=1
ENTRYPOINT []
