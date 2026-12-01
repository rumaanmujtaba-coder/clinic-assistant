# ADR 0008: SMS through a local mock outbox adapter

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

Reminders, waitlist offers and "summary ready" notices are naturally sent by SMS. Any real SMS
leaves the premises over the mobile network, and a hosted SMS API is also a runtime outbound
call (CLAUDE.md rule 5). The project runs on a 2-day timeline and has no gateway hardware.

## Options considered

1. **Hosted SMS API.** Rejected: runtime outbound network call from a service (rule 5).
2. **On-premises GSM modem gateway.** No internet involved, but the message still crosses the
   mobile network. Needs hardware, a SIM and a driver service. This is the production option.
3. **Local mock outbox adapter** (chosen for this project).

## Decision

- The worker's SMS channel is a **mock adapter**. It writes each message that passed the output
  gate to an `sms_mock_outbox` table. The **front-desk console shows it** (recipient, template id,
  rendered text, time). **Nothing leaves the machine.**
- The adapter implements the same interface a GSM gateway adapter would. Switching later is a
  configuration and adapter change plus a new ADR, not a redesign.
- **Content (now and in production): date, time and clinic only**, plus how to confirm or
  cancel. Never the patient name, clinician name or specialty, reason for visit, tests, results
  or any clinical content. SMS templates are tagged `channel=sms, phi=false`, and a test checks
  their slot types.
- Inbound SMS replies (waitlist `1`) are simulated through the same console in the demo.

## Consequences

- Reminders and waitlist offers can be demonstrated and tested end to end with no network.
- Delivery behaviour (delays, failures, costs) isn't exercised. The adapter has a fault-injection
  switch for the degradation tests.
- Production needs: GSM modem hardware, a SIM contract, a driver service on the internal network
  and a hazard review of SMS content (hazard log H-11).

## Evidence

Owner decision of 2026-12-01 (design doc §10, item 2).
