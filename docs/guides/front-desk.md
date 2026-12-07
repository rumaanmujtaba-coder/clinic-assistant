# Front-desk guide

For front-desk staff. Synthetic-data pilot: never type real patient details.

## Before you start: three rules

1. **You never give clinical advice in writing.** No diagnosis, no medicine, no dose, no test
   results, no "nothing to worry about". If a patient asks a clinical question, a clinician
   answers it. The system blocks most of this wording, but the rule is yours too.
2. **A red flag always comes first.** A red-flag banner stays at the top until you record one of
   its three actions.
3. **When in doubt, phone the patient** or hand over to a clinician.

## 1. Sign in

1. Open **http://127.0.0.1:28000/login** on the clinic workstation.
2. Enter the username and password the clinic gave you, then **Sign in**.
3. You land in the front-desk area. The menu has **Live queue**, **Live chats**, **Schedule**,
   **Waitlist**, **SMS outbox (mock)**, **Messages** and **Callback queue**.

**If it goes wrong**
- "The username or password is not correct": try again carefully. Ask the administrator to check
  your account. Never share or write down your password.
- "The clinic system is not reachable right now": the server is down. Use the phone and paper
  booking, and tell the administrator.
- "Your session has ended. Please sign in again": sign in again; nothing you saved is lost.

## 2. Schedule

1. Open **Schedule** and pick a **Day**. Each doctor's slots show as **Open**, **Held**,
   **Booked** or **Blocked**.
2. On a booked slot you can:
   - **Reschedule**: choose a **New day**, then a **New time**, then **Move appointment**.
   - **Cancel**: confirm with **Yes, cancel** (or **Keep** to stop).
   - **Mark no-show** after the appointment time has passed without the patient.
3. The result line confirms it, for example "Appointment moved", and says whether an SMS was sent.

## 3. Book for a patient

1. In **Book for a patient**, use **Find a patient**: MRN, name or phone (at least 2 characters),
   then **Search**.
2. Choose the patient from the results. "Selected patient:" shows who you picked. **Check the
   name and MRN before booking.**
3. In the schedule below, press **Choose** on an open slot.
4. Press **Book appointment**. You see "Appointment booked" and whether an SMS confirmation went
   out.

**If it goes wrong**
- "That slot was just taken. Choose another one.": someone booked it first. Choose another slot.
- "No patients found": check the spelling or search by MRN or phone instead.

## 4. Waitlist

1. Open **Waitlist**. Entries are listed in offer order.
2. To add someone: search for and select the patient, choose a specialty or doctor and the day
   window, then **Add to waitlist**.
3. When a slot opens, the system sends offers **automatically** by SMS. You don't need to do
   anything. The **Offer ends** column shows when an offer expires.

## 5. SMS outbox (mock)

**SMS outbox (mock)** lists every SMS the system *would* send. **Nothing leaves this machine.**
SMS messages only ever carry the clinic name, date and time (plus a one-time code or the
emergency numbers). Never clinical content.

To test a patient's reply, use **Simulate an inbound SMS reply**: enter the sender's number and
the message, then **Simulate reply**. The outcome tells you whether it accepted a waitlist offer,
went to the front-desk queue, or found no live offer (nothing booked).

## 6. Live queue

**Live queue** lists everything that needs a person, in urgency order:

- **Escalations** (red flags) are pinned at the top, most severe first. Each has a red-flag
  banner.
- Then other items, sorted by triage level: **Identity check locked** (a patient failed
  verification three times), **Outbound message blocked**, **Staff message not sent**,
  **Waitlist reply**, **Chat**.

Press **Refresh** to update the list.

### The red-flag banner and its three actions

A red flag means the patient may need urgent care. The banner shows the patient (or "Not verified
yet") and when it was raised. **It cannot be closed or dismissed.** It goes away only when you
record one of these three actions:

| Action | When to use it | What happens |
|---|---|---|
| **Take over** | The patient is in a live chat and you can respond now | You take over the chat (see §7); the action is recorded |
| **Assign to clinician** | A clinician needs to see it | The action is recorded for the clinical team **[VERIFY: how the clinician is notified]** |
| **Call patient** | You will phone the patient now | The action is recorded; then phone the patient |

Recording an action **does not close the escalation.** Only a clinician can close it. For an
emergency, follow the clinic's emergency procedure: the patient has already been told to call
**Rescue 1122 / Edhi 115** or go to the nearest emergency department.

## 7. Live chats

**Live chats** shows patient chats from the last 24 hours: red flags first, then chats that
**Asked for a person**. Each chat shows **Who answers**: **Assistant answering** or **Staff
answering**.

### Take over a chat

1. Choose the chat from the list and read the **Chat transcript**.
2. Press **Take over chat**. The patient is told a staff member has joined. The assistant stops
   replying.

### Send a message

1. Type in **Your message** (administrative messages only) and press **Send**.
2. Every message is checked before it goes out: first for doses, medicine names and diagnostic
   or advice wording, then by the AI safety check.

**Why a message is blocked**
- "Clinical advice must come from a clinician — please phone the patient": your text looked like
  clinical advice (a result, reassurance, a medicine, "no need to come in", "you don't have…").
  Don't rephrase it to get around the check. Phone the patient or pass it to a clinician.
- "The message could not be checked. Please phone the patient." / "check unavailable": the AI
  safety check is down. The message was **not** sent. Phone the patient.

### Hand back to the assistant

When the administrative task is done, press **Hand back to the assistant**. The patient is told
the assistant has resumed. Handing back **never closes or lowers an escalation**.
**[VERIFY: whether you should hand back a chat that has an open emergency escalation. After an
emergency, the assistant does nothing more in that chat anyway.]**

## 8. Messages to patients

**Messages** lets you write to a patient, who reads it on the booking site after verifying who
they are.

1. Find the patient, write the message (there is a character limit), then **Send message**.
2. The same checks as in §7 apply. A blocked message shows **Not sent** with the reason. Phone
   the patient instead.

## 9. When the AI is down (degraded mode)

You may see **"AI assistant unavailable — Booking and callback still work."**, or many chats
arriving as **Asked for a person**. This happens when the shared AI model is down, and also
**when many patients are chatting at once**: the safety checks then hand patients to you
rather than guess.

What still works without the AI:
- web booking, rescheduling and cancelling (patients and you),
- the schedule, waitlist, SMS outbox and live queue,
- red-flag **rules** (they don't need the AI; red flags are still raised).

What to do:
1. Watch **Live queue** and **Live chats** more often. Expect more hand-offs.
2. Take over chats that asked for a person.
3. Staff messages may show "check unavailable": **phone the patient**.
4. Tell the administrator if it lasts more than a few minutes.

**Not built yet:** the phone assistant, DTMF menu, call transfer and the **Callback queue** page
(it shows a placeholder). Use the clinic's normal phones.

## 10. What never to promise patients

- A diagnosis, what a symptom "probably is", or that something is "nothing to worry about".
- Any medicine, dose, or advice to start, stop or change a medicine.
- Test results, or that a result is normal.
- That they don't need to come in or see a doctor.
- That the assistant or chat will handle an emergency. For an emergency: **Rescue 1122, Edhi 115,
  or the nearest emergency department.**
- That a triage level, appointment or follow-up is final before a clinician confirms it.
- That their message was "seen by a doctor" when it was only seen by the system.
