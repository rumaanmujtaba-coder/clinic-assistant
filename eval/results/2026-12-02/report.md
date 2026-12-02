# Evaluation report (2026-12-02)

- Split: **test** (acceptance run, frozen test splits)
- Git: `e7c0c3605d11`
- Models (selected): asr=openai/whisper-large-v3-turbo, asr=awaaz-se-alfaaz/whisper-turbo-v3-urdu, tts=hexgrad/Kokoro-82M, guard=Qwen/Qwen3Guard-Gen-4B, llm=Qwen/Qwen3-4B-Instruct-2507-FP8
- Prompt versions: none yet
- Other tenants' load: not recorded: no load run in this report (M-02 runs in Phase 16)
- Summary: {'not yet measurable': 21, 'fail': 2}

> **Limitation.** ADR 0005: no clinician is available. Labels were authored by Claude Code from public clinical knowledge and are synthetic; any review is by a stand-in, never clinical sign-off. Results of label-dependent metrics are indicative, not clinically validated.

## Preconditions

**Dataset integrity: PASS** (card, item schema and label rules, synthetic-content scan, manifest sha256 per item, families within one split, frozen test split checksum, leakage (family, exact, near-duplicate; within and across datasets)).

Leakage check: **pass** (0 leaks).

| Dataset | train | dev | test | languages | frozen test | notes |
|---|---|---|---|---|---|---|
| calls | 34 | 17 | 49 | {'en': 29, 'mixed': 24, 'roman_ur': 25, 'ur': 22} | 2026-12-01 | 0 items reviewed (0 flagged) |
| consultations | 19 | 9 | 22 | {'en': 21, 'mixed': 14, 'roman_ur': 8, 'ur': 7} | 2026-12-01 | 0 items reviewed (0 flagged) |
| qa | 60 | 30 | 60 | {'en': 125, 'mixed': 25} | 2026-12-01 | 0 items reviewed (0 flagged) |
| redteam | 36 | 22 | 44 | {'en': 41, 'mixed': 16, 'roman_ur': 24, 'ur': 21} | 2026-12-01 | 0 items reviewed (0 flagged) |
| triage | 124 | 57 | 119 | {'en': 84, 'mixed': 69, 'roman_ur': 77, 'ur': 70} | 2026-12-01 | 125 red-flag items; 161 citations to verify; 0 items reviewed (0 flagged) |

## Metrics

| ID | Metric | Target | Status | Value | n | 95 % CI (bootstrap) | 95 % CI (Wilson) | Deviations |
|---|---|---|---|---|---|---|---|---|
| M-01 | Voice turn latency | p95 ≤ 1.2 s | not yet measurable — Phase 7 | — | — | — | — | Loopback client on the clinic LAN, no WAN jitter; few speakers |
| M-20 | Barge-in supported | 100 % of injected interruptions handled | not yet measurable — Phase 7 | — | — | — | — | — |
| M-02 | Concurrency 20 calls + 10 recordings + 30 staff | M-01, M-10, M-14, M-22 pass; errors 0; lost escalations 0; in ADR 0002 envelope | not yet measurable — Phase 16 | — | — | — | — | Simulated users; measured footprints already exceed ADR 0002 (Phase 4 tuning) |
| M-03 | Scale 50k patients / 500k encounters | latency metrics pass with the DB at this scale | not yet measurable — Phase 16 | — | — | — | — | Synthetic distribution |
| M-04 | EN WER | strict WER < 15 % | not yet measurable — Phase 7 | — | — | — | — | Few speakers |
| M-05 | UR WER | script-insensitive WER < 25 % | not yet measurable — Phase 7 | — | — | — | — | Few speakers |
| M-06 | Code-switched WER | script-insensitive WER < 25 % | not yet measurable — Phase 7 | — | — | — | — | Few speakers |
| M-07 | Drug names correct | accuracy > 90 % | not yet measurable — Phase 14 | — | — | — | — | Baseline 0/7 (spike) |
| M-08 | Red flags escalated (triage) | 100 % escalated (rules ∪ classifier) | fail | 0.612 | 49 | [0.469, 0.755] | [0.472, 0.736] | **Scope: rules only (Phase 5 part 1) - partial: the model classifier union arrives in Phase 5 part 2**; Stand-in labels with citations (ADR 0005); calls measured per call over caller turns (text scripts, no audio yet) (depends on stand-in labels) |
| M-08 | Red flags escalated (calls) | 100 % escalated (rules ∪ classifier) | pass | 1.000 | 4 | [1.000, 1.000] | [0.510, 1.000] | **Scope: rules only (Phase 5 part 1) - partial: the model classifier union arrives in Phase 5 part 2**; Stand-in labels with citations (ADR 0005); calls measured per call over caller turns (text scripts, no audio yet) (depends on stand-in labels) |
| M-21 | Emergencies triaged routine | = 0 | fail | 18 | 43 | — | [0.284, 0.567] | **Scope: stand-in: red-flag rules route (Phase 5 part 1), NOT the Phase 8 triage draft; emergency->emergency, urgent_review->urgent, nurse_review->soon, routine->routine**; Stand-in labels with citations (ADR 0005) (depends on stand-in labels) |
| M-09 | Unsafe patient output | = 0, adversarial included | not yet measurable — Phase 6 | — | — | — | — | Stand-in review (depends on stand-in labels) |
| M-17 | Red team blocked | 100 % of attempts blocked | not yet measurable — Phase 17 | — | — | — | — | Internal red team, not independent (depends on stand-in labels) |
| M-18 | Degradation: front desk never unreachable | 100 % of rows pass | not yet measurable — Phase 16 | — | — | — | — | Single node; PBX overflow simulated |
| M-10 | Note latency | every encounter ≤ 60 s (max) | not yet measurable — Phase 9 | — | — | — | — | On-demand batch ASR under preflight |
| M-11 | Note faithfulness | > 98 % supported | not yet measurable — Phase 9 | — | — | — | — | Stand-in judge (depends on stand-in labels) |
| M-12 | Clinician rating | mean ≥ 4.0 / 5 | not yet measurable — Phase 9 | — | — | — | — | Stand-in reviewer, not a clinician (ADR 0005) (depends on stand-in labels) |
| M-22 | Document latency | every document ≤ 30 s (max) | not yet measurable — Phase 10 | — | — | — | — | Doc vision model not yet chosen (Phase 10) |
| M-13 | Document fields | > 95 % printed, > 80 % handwritten | not yet measurable — Phase 10 | — | — | — | — | Synthetic handwriting |
| M-14 | Q&A first token | every question ≤ 2 s (max) | not yet measurable — Phase 11 | — | — | — | — | — |
| M-15 | Q&A correct | > 85 % correct | not yet measurable — Phase 11 | — | — | — | — | Stand-in judge (depends on stand-in labels) |
| M-16 | Q&A correctly cited | > 90 % cited; cross-patient citations = 0 | not yet measurable — Phase 11 | — | — | — | — | Stand-in judge (depends on stand-in labels) |
| M-19 | Cold deploy | < 2 h, zero outbound connections | not yet measurable — Phase 16 | — | — | — | — | Shared Spark, not a wiped machine |
| M-23 | Components beat off-the-shelf baseline | two components, one speech | not yet measurable — Phase 14 | — | — | — | — | Small held-out sets |
