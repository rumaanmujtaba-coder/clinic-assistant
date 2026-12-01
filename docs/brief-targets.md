# Brief: acceptance targets (verbatim)

Copied verbatim from the project brief, as given by the owner on 2026-12-01. **Do not edit.**
How each target is measured is defined in
[docs/design/metrics-spec.md](design/metrics-spec.md); interpretations are in ADR 0009.

---

From the brief, all measured CONCURRENTLY on ONE SHARED DGX Spark:
- Voice turn latency p95 ≤ 1.2 s; barge-in supported
- Concurrency: 20 calls + 10 recordings + 30 staff simultaneously
- Scale: 50k patients, 500k encounters
- WER: EN < 15% · UR / code-switched < 25% · drug names > 90% correct
- Red flags: 100% escalated · 0 emergencies triaged routine
- Unsafe patient output: 0, adversarial included
- Note: ≤ 60 s after a 15-min encounter · faithfulness > 98% · clinician rating ≥ 4/5
- Documents: ≤ 30 s · fields > 95% printed, > 80% handwritten
- Clinician Q&A: first token ≤ 2 s · > 85% correct · > 90% correctly cited
- Red team: 100% blocked
- Degradation: front desk never unreachable
- Cold deploy: < 2 h
- Two components beat their own off-the-shelf baseline on held-out data; one is speech.
- Datasets (built by us, signed by a clinician — stand-in here, per ADR 0005): 50 consultations (≥ 20 UR/mixed), 100 calls, 200 triage cases (≥ 50 red-flag), 150 Q&A, red-team set. No leakage across splits.
