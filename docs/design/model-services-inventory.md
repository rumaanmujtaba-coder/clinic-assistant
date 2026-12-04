# Model services inventory (other DGX Sparks)

- **Status:** Reference, 2026-12-03 (owner list; ADR 0016).
- **Every entry below is reference / development only. None is part of the evaluated pipeline.**
  The brief's constraint "One DGX Spark. Shared." means the evaluated pipeline uses only
  services on **spark-214e (DGX-3)**; see ADR 0016.
- **Changed 2026-12-04 (ADR 0020):** the shared chat/embed/rerank services now run on **DGX-4
  (spark-b969)** and the evaluated pipeline uses them through clinic-egress: an open deviation
  from "One DGX Spark". Only those three DGX-4 ports are used; the rest of this list stays
  reference only.
- **Never contact or modify other machines.** Endpoints are TODO on purpose: the owner requests
  one only if a later phase needs it. Nothing here was probed.
- A model on this list is usable only if it is also in `docs/licences.md` with a commercial
  licence (CLAUDE.md rule 5), whatever machine serves it.

## The machine we run on (for contrast)

| Host | Service | Model | Role | Used by us |
|---|---|---|---|---|
| DGX-3 spark-214e | `qwen3-30b` (other team) | Qwen3-30B-A3B-Instruct-2507-FP8 | chat | **Yes: evaluated pipeline** (ADR 0016) |
| DGX-3 spark-214e | `qwen-embed` (other team) | Qwen3-Embedding-0.6B | embedding | **Yes: evaluated pipeline** |
| DGX-3 spark-214e | `qwen-rerank` (other team) | Qwen3-Reranker-0.6B | reranking | **Yes: evaluated pipeline** |

## Other Sparks: reference / development only, not part of the evaluated pipeline

| Host | Model | Kind | Licence status (registry) | Notes | Endpoint |
|---|---|---|---|---|---|
| DGX-1 spark-3369 | qwen3-vl-30b-a3b-fp8 | vision-language | **to check** via `scripts.models.scan` before any use | Phase 10 (documents) reference | TODO |
| DGX-1 spark-3369 | paddleocr-vl-1.6 | OCR (VLM) | **to check** | Phase 10 reference | TODO |
| DGX-1 spark-3369 | qwen3-asr-0.6b | ASR | to check | not selected (ADR 0004: whisper-large-v3-turbo + Urdu adapter) | TODO |
| DGX-1 spark-3369 | omnivoice | TTS | **REJECTED: no licence** (ADR 0003, 2026-12-01) | rejected regardless of host | (none) |
| DGX-2 spark-46ef | qwen3.6-35b-a3b-fp8 | chat | to check | reference only | TODO |
| DGX-2 spark-46ef | whisper-large-v3-turbo | ASR | MIT, in `docs/licences.md` | we run our own (Phase 7) | TODO |
| DGX-2 spark-46ef | omnivoice | TTS | **REJECTED: no licence** | rejected regardless of host | (none) |
| DGX-2 spark-46ef | qwen3-embedding-4b | embedding | to check | reference only | TODO |
| DGX-4 spark-b969 | qwen3.6-35b-a3b-fp8 | chat | to check | reference only | TODO |
| DGX-4 spark-b969 | (LLM under a hash name) | unknown | **unidentified: do not use** | no model card, no licence | (none) |

## Rules

- Using any of these in a later phase needs: the owner's endpoint request, a registry entry
  (manifest + lock + licence check), an ADR, and a statement that it is development only unless
  the brief constraint changes.
- Phase 10 (documents): `paddleocr-vl-1.6` and `qwen3-vl-30b-a3b-fp8` are references for what
  a document model can do; the evaluated document pipeline still has to run on spark-214e.
