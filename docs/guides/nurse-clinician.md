# Nurse and clinician guide

For nurses and clinicians. Synthetic-data pilot: never type real patient details. No clinician
has reviewed the AI's labels or rules yet (ADR 0005), so treat every AI proposal as unvalidated.

## 1. What the AI does and doesn't do

**It does**
- Answer patients in chat with **approved templates and FAQ passages only**: booking, opening
  hours, location, fees, preparation, the clinic's services.
- Ask intake questions (onset, severity, history) and write a **draft** triage level for you.
- Look for **red flags** on every patient message, using two independent checks: fixed rules
  (English, Urdu script, Roman Urdu, mixed) **and** an AI classifier. Either one is enough to
  raise a red flag. If the AI check fails, times out or is unsure, the case is treated as a red
  flag and goes to a person.
- Refuse requests for clinical content and pass health questions to staff.

**It doesn't**
- Diagnose, prescribe, give doses or interpret results. No code path sends AI-written text to a
  patient.
- Make anything final. Triage levels, notes, documents and follow-ups are drafts until a nurse or
  clinician confirms them, and the server enforces it.
- Lower, cancel or close an escalation. **Only a clinician can close one.**
- Show the triage level to the patient.

## 2. The red-flag routes

When a red flag is raised, the patient's chat takes one of three routes:

| Route | What the patient gets | Who is alerted | The chat afterwards |
|---|---|---|---|
| **Emergency** | Emergency advice (Rescue 1122, Edhi 115, nearest emergency department) and an offer of a person | Front desk and clinician | The assistant does nothing more in that chat |
| **Urgent** | An urgent-review notice, then the earliest **same-day** time to book, or "staff will call you today" if none is free | Clinician; front desk too if no same-day time | Continues for admin tasks only (booking, FAQs) |
| **Nurse review** | Nothing extra; the patient is not told | Nurse | Continues normally |

Any suicidal thought, direct or indirect, always goes to **Emergency**. If the AI safety check
blocks a message that also mentions health, the case goes to at least nurse review.

The escalation stays **open** whichever route it takes, until a clinician closes it.

## 3. Confirm or change a triage level

1. Sign in at **http://127.0.0.1:28000/login** and open **Triage** (Triage proposals).
2. Each proposal shows the **Proposed level** (marked *draft*), the **Patient's words**, **Why
   proposed**, and any **Open escalations** with the **lowest allowed level**.
3. Then either:
   - **Confirm proposed level**, if you agree; or
   - choose another **Level** (routine, soon, urgent, emergency), write the **Reason for the
     change**, and press **Change level**.
4. You see "Saved and recorded in the audit log." The level now takes effect, for example in the
   front-desk queue order.

**Rules the server enforces**
- **You cannot choose a level below an open escalation.** Those levels are not offered. If you
  try through another route, it is refused: "That level is below an open escalation and was
  refused." To go lower, a clinician must first close the escalation (§4).
- A change needs a reason.
- Front desk, admin and patients cannot confirm triage.

**If it goes wrong**
- "This proposal was already handled. Refresh the list.": a colleague got there first. Refresh.
- "Patient not verified yet": the patient hasn't confirmed their identity in the chat. You can
  still triage, but check the identity before calling them.

## 4. Respond to an escalation

1. The front desk records one of three actions on each red flag: **Take over**, **Assign to
   clinician** or **Call patient**. **[VERIFY: how an assigned clinician is notified.]**
2. Contact the patient as the route requires: same day for urgent, now for an emergency.
3. Record your clinical decision in the clinic's normal clinical record. This system does not hold
   clinical notes yet.

## 5. Close (resolve) an escalation: clinicians only

Closing adds a **new** record with your reason. The original escalation is never changed. Nurses,
front desk and admin cannot close one.

The **Escalations** screen is not built yet (it shows a placeholder). Until it is, a clinician
closes an escalation from a terminal on the clinic server. **[VERIFY: interim method; the owner
may prefer to do this for you.]**

List the open escalations (you are asked for your username and password; the password is hidden):

```bash
uv run python - <<'EOF'
import getpass, json, urllib.request
B = "http://127.0.0.1:28000/api"
body = json.dumps({"username": getpass.getpass("Username (hidden): "),
                   "password": getpass.getpass("Password: ")}).encode()
req = urllib.request.Request(B + "/auth/login", body, {"Content-Type": "application/json"})
tok = json.load(urllib.request.urlopen(req))["token"]
req = urllib.request.Request(B + "/escalations/open", headers={"Authorization": "Bearer " + tok})
for e in json.load(urllib.request.urlopen(req)):
    print(e["id"], e["severity"], e["channel"], e["raised_at"], ",".join(e["reason_codes"]))
EOF
```

Close one (replace `ESCALATION_ID` and the reason; the reason is stored in the audit log, so
**no real patient details**):

```bash
uv run python - ESCALATION_ID "Phoned patient, assessed, booked for review tomorrow." <<'EOF'
import getpass, json, sys, urllib.request
B = "http://127.0.0.1:28000/api"
esc, reason = sys.argv[1], sys.argv[2]
body = json.dumps({"username": getpass.getpass("Username (hidden): "),
                   "password": getpass.getpass("Password: ")}).encode()
req = urllib.request.Request(B + "/auth/login", body, {"Content-Type": "application/json"})
tok = json.load(urllib.request.urlopen(req))["token"]
req = urllib.request.Request(B + f"/escalations/{esc}/resolve", json.dumps({"reason": reason}).encode(),
                             {"Content-Type": "application/json", "Authorization": "Bearer " + tok})
print(json.load(urllib.request.urlopen(req)))
EOF
```

**If it goes wrong**
- HTTP 403: your account is not a clinician account, or it has been deactivated.
- HTTP 409 "already resolved": a colleague already closed it.
- HTTP 404: wrong id. List the open escalations again.

## 6. When the AI is down or busy

When the shared AI model is down, or many patients are chatting at once, the AI checks **fail
safe**: patients are handed to staff and you may see more **nurse review** alerts marked "AI check
unavailable". The fixed red-flag rules keep running without the AI. Expect more alerts, not fewer.
Nothing is silently passed as routine.
