# eval/spikes: Phase 0 feasibility spikes (DEV ONLY)

These scripts answer "can this model do the job within the ADR 0002 budget?". They are **not**
the evaluation harness (Phase 3), and their numbers are **indicative only**:
- The audio is one speaker and 12 clips (`datasets/spike_audio`).
- The text is synthetic, written by Claude and not reviewed (`datasets/spike_text`, ADR 0005).

## Rules (ADR 0002 / ADR 0003)

- **One component at a time.** Each driver refuses to start unless
  `MemAvailable ≥ cap + 6 GiB`, and always stops what it started.
- **Offline.** Containers run with `--network none` and `HF_HUB_OFFLINE=1`, with the HF cache
  mounted read-only. Models are pinned to manifest revisions.
- **Images.** vLLM spikes use `clinic-vllm:0.27.1`. Audio and TTS spikes use `clinic-spike:0.1`,
  built from `docker/Dockerfile` (adds Kokoro, Silero VAD, peft, onnxruntime and espeak-ng; see
  the licences in `docs/licences.md`).

## Runs

```bash
# vLLM-served models: NAME REPO REVISION CAP_GIB MAX_MODEL_LEN MAX_NUM_SEQS BENCH [args]
./run_vllm_spike.sh guard4b  Qwen/Qwen3Guard-Gen-4B          <rev> 10 2048 8  guard_bench.py
./run_vllm_spike.sh guard06b Qwen/Qwen3Guard-Gen-0.6B        <rev> 2  2048 8  guard_bench.py
./run_vllm_spike.sh llm8b    Qwen/Qwen3-8B-FP8               <rev> 13 4096 20 llm_bench.py --thinking-off
./run_vllm_spike.sh llm4b    Qwen/Qwen3-4B-Instruct-2507-FP8 <rev> 13 4096 20 llm_bench.py

# spike-image jobs: CAP_GIB SCRIPT  (IMAGE=clinic-vllm:0.27.1 for torch/transformers-only jobs)
IMAGE=clinic-vllm:0.27.1 ASR_PROMPT="..." ./run_gpu_job.sh 5 asr_spike.py && python3 score_asr.py
./run_gpu_job.sh 3 tts_spike.py
./run_gpu_job.sh 2 turn_spike.py
```

Results go to `results/` as JSON. `*.server.log` files are gitignored. TTS samples are in
`results/tts_samples/` for a human listening check.
