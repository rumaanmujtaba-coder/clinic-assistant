# Staff guides

Short, task-based guides for the AI Clinic Assistant **as it exists today** (December 2026). This
is a **synthetic-data pilot**: every patient, appointment and message in the system is made up.
Never enter real patient details.

| Guide | For | Covers |
|---|---|---|
| [front-desk.md](front-desk.md) | Front-desk staff | Signing in, schedule, booking, waitlist, SMS outbox, live queue, live chats, red-flag banner, when the AI is down |
| [nurse-clinician.md](nurse-clinician.md) | Nurses and clinicians | Triage proposals, escalations and closing them, what the AI does and doesn't do, red-flag routes |
| [owner-admin.md](owner-admin.md) | Project owner / administrator | Starting the stack, model endpoints, template approval, override and withdrawal, accounts, the 4B rule, capacity limit, audit log |
| [lan-access.md](lan-access.md) | All staff using their own PC | The HTTPS address on the clinic network, accepting the certificate, getting an account, sign-in lockout, the microphone on /call (ADR 0039) |

Items marked **[VERIFY]** are things the guide author could not confirm from the code and docs.
The owner should check them.

## Coming soon

These parts are not built yet. Their guides are added when each phase lands.

- **Voice calls** (Phase 7): phone assistant, DTMF menu, transfer to a person, callback queue.
- **Consultation notes** (Phase 9): recording, draft notes, reviewing and approving.
- **Documents** (Phase 10): uploading, reading extracted fields, approving.
- **Clinician Q&A** (Phase 11): asking questions about one patient's record, with citations.
- **Follow-ups** (Phase 12), and the admin screens for service health, AI quality, audit log
  and templates (Phase 13). Those menu items exist now but only show a placeholder page.
