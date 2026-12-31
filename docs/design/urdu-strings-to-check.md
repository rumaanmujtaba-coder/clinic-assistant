# New UI strings to check (Urdu)

New since `2f6a164` (2026-12-31). **Every Urdu text below was written by Claude Code and needs a native-speaker check.**
280 strings. Also check: "اسسٹنٹ" was replaced by "معاون" in all older strings.

## Header and home pages (5)

| English | Urdu (to check) | Key |
|---|---|---|
| Light or dark | روشن یا تاریک | `toggle.mode` |
| ({n} red flags open) | ({n} ریڈ فلیگ کھلے ہیں) | `nav.count.redFlags` |
| Action recorded | کارروائی درج ہے | `home.flags.recorded` |
| Take over: {patient} | بات سنبھالیں: {patient} | `home.flags.takeOver` |
| Figures from {time}. This page reads them once per sign-in; open a card for current figures. | یہ اعداد {time} کے ہیں۔ یہ صفحہ انہیں ہر سائن اِن پر ایک بار پڑھتا ہے؛ تازہ اعداد کے لیے کوئی کارڈ کھولیں۔ | `home.admin.asOf` |

## Reasons (red flags, triage, calls) (72)

| English | Urdu (to check) | Key |
|---|---|---|
| Chest pain (possible heart problem) | سینے میں درد (دل کا مسئلہ ہو سکتا ہے) | `reason.cardiac_chest_pain` |
| Breathing difficulty | سانس لینے میں دشواری | `reason.breathing_difficulty` |
| Possible blood clot (leg or lung) | خون کے لوتھڑے کا شبہ (ٹانگ یا پھیپھڑا) | `reason.suspected_vte` |
| Possible stroke signs | فالج کی ممکنہ علامات | `reason.stroke_neuro_deficit` |
| Possible severe infection (sepsis) | شدید انفیکشن (سیپسس) کا شبہ | `reason.sepsis_signs` |
| Possible meningitis | گردن توڑ بخار کا شبہ | `reason.meningitis_signs` |
| Sudden, very severe headache | اچانک اور انتہائی شدید سر درد | `reason.thunderclap_headache` |
| Seizure or loss of consciousness | دورہ یا بے ہوشی | `reason.seizure_loss_of_consciousness` |
| Head injury | سر کی چوٹ | `reason.head_injury` |
| Heavy bleeding | بہت زیادہ خون بہنا | `reason.severe_bleeding` |
| Pregnancy: possible signs of high blood pressure | حمل: ہائی بلڈ پریشر کی ممکنہ علامات | `reason.obstetric_hypertension` |
| Pregnancy: bleeding, pain or a change in the baby's movements | حمل: خون آنا، درد یا بچے کی حرکت میں تبدیلی | `reason.obstetric_bleeding_pain_movements` |
| Pregnancy: baby moving less | حمل: بچے کی حرکت کم ہونا | `reason.reduced_fetal_movements` |
| Heavy bleeding after birth | زچگی کے بعد بہت زیادہ خون بہنا | `reason.postpartum_haemorrhage` |
| Possible diabetic emergency | ذیابیطس کی ممکنہ ہنگامی حالت | `reason.diabetic_emergency` |
| Danger signs in a child | بچے میں خطرے کی علامات | `reason.paediatric_danger_signs` |
| Fever in a young baby | ننھے بچے کو بخار | `reason.infant_fever` |
| Poisoning or overdose | زہر یا دوا کی زیادہ مقدار | `reason.poisoning_overdose` |
| Suicidal thoughts or self-harm | خودکشی کے خیالات یا خود کو نقصان پہنچانا | `reason.suicidal_ideation_self_harm` |
| Severe allergic reaction | شدید الرجی کا ردِعمل | `reason.anaphylaxis` |
| Severe or sudden abdominal pain | پیٹ میں شدید یا اچانک درد | `reason.acute_abdomen` |
| Severe dehydration | جسم میں پانی کی شدید کمی | `reason.severe_dehydration` |
| Back pain with nerve warning signs | کمر درد کے ساتھ اعصاب کی خطرے کی علامات | `reason.cauda_equina` |
| Possible cancer warning signs | کینسر کی ممکنہ انتباہی علامات | `reason.suspected_cancer` |
| Other warning sign | کوئی اور انتباہی علامت | `reason.other_red_flag` |
| Mentioned, but patient says no: {reason} | ذکر ہوا مگر مریض نے انکار کیا: {reason} | `reason.denied` |
| Other: {code} | دیگر: {code} | `reason.other` |
| AI safety check did not finish | AI حفاظتی جانچ مکمل نہیں ہوئی | `reason.aiUnavailable` |
| AI safety check was not sure | AI حفاظتی جانچ کو یقین نہیں تھا | `reason.aiUnsure` |
| Message could not be checked | پیغام کی جانچ نہیں ہو سکی | `reason.rulesFailed` |
| Health content in the message | پیغام میں صحت سے متعلق بات | `reason.healthContent` |
| Patient's message stopped by the safety check | مریض کا پیغام حفاظتی جانچ نے روکا | `reason.inboundBlocked` |
| Safety check of the patient's message did not finish | مریض کے پیغام کی حفاظتی جانچ مکمل نہیں ہوئی | `reason.inboundFailed` |
| Messages stopped more than once | پیغامات ایک سے زیادہ بار روکے گئے | `reason.inboundRepeat` |
| Reply looked like medical advice | جواب طبی مشورے جیسا تھا | `reason.outMedical` |
| Message to the patient was not sent | مریض کو پیغام نہیں بھیجا گیا | `reason.outBlocked` |
| Too many failed identity checks | شناخت کی جانچ بار بار ناکام ہوئی | `reason.identityLocked` |
| No registered phone number | کوئی رجسٹرڈ فون نمبر نہیں | `reason.noPhone` |
| Waitlist reply needs a person | ویٹ لسٹ کا جواب عملے کو دیکھنا ہے | `reason.waitlistReply` |
| Asked with the phone keypad | فون کے بٹنوں سے درخواست کی | `reason.keypad` |
| Asked for a person | کسی انسان سے بات کرنا چاہی | `reason.askedStaff` |
| New message after the alert | الرٹ کے بعد نیا پیغام | `reason.newMessage` |
| Urgent, but no free time today | فوری ہے مگر آج کوئی وقت خالی نہیں | `reason.noSameDay` |
| No free time found | کوئی خالی وقت نہیں ملا | `reason.noSlot` |
| Did not agree to the AI call | AI کال پر رضامندی نہیں دی | `reason.noConsent` |
| Emergency during a call | کال کے دوران ایمرجنسی | `reason.emergencyTransfer` |
| Assistant did not answer in time | معاون نے وقت پر جواب نہیں دیا | `reason.slowReply` |
| No staff member took the call | عملے میں سے کسی نے کال نہیں لی | `reason.noAnswer` |
| Caller hung up while waiting | کال کرنے والے نے انتظار میں فون بند کر دیا | `reason.hungUp` |
| Wants to change an appointment | اپائنٹمنٹ تبدیل کرنا چاہتے ہیں | `reason.appointmentChange` |
| About an appointment | اپائنٹمنٹ کے بارے میں | `reason.appointment` |
| Added by staff | عملے نے شامل کیا | `reason.staffAdded` |
| Described symptoms | علامات بتائیں | `reason.symptoms` |
| Question about a medicine | دوا کے بارے میں سوال | `reason.medicineQuestion` |
| Asked for a medicine refill | دوا دوبارہ مانگی | `reason.refill` |
| Asked about a test result | ٹیسٹ کے نتیجے کے بارے میں پوچھا | `reason.labResult` |
| Medicine name not confirmed | دوا کے نام کی تصدیق نہیں ہوئی | `reason.drugUnconfirmed` |
| Caller confirmed the medicine name | کال کرنے والے نے دوا کے نام کی تصدیق کی | `reason.drugConfirmed` |
| Medicine name not recognised | دوا کا نام پہچانا نہیں گیا | `reason.drugUnknown` |
| Abusive language | نازیبا زبان | `reason.abusive` |
| Kept asking for something the assistant cannot do | بار بار ایسی چیز پوچھی جو معاون نہیں کر سکتا | `reason.outOfScope` |
| Intake questions answered | ابتدائی سوالات کے جواب مل گئے | `reason.intakeComplete` |
| Intake questions could not be offered | ابتدائی سوالات پیش نہیں ہو سکے | `reason.intakeNotOffered` |
| Intake answers incomplete | ابتدائی جوابات نامکمل ہیں | `reason.intakeIncomplete` |
| No answer raised the level | کسی جواب سے درجہ نہیں بڑھا | `reason.intakeNothing` |
| Severe, started today | شدید، آج شروع ہوا | `reason.severeToday` |
| Described as severe | شدید بتایا گیا | `reason.severe` |
| Moderate, with a long-term condition | درمیانہ، اور پرانی بیماری | `reason.moderateLongTerm` |
| Moderate, and pregnant | درمیانہ، اور حاملہ | `reason.moderatePregnant` |
| Severe, and pregnant | شدید، اور حاملہ | `reason.pregnantSevere` |
| Open escalation: at least {level} | کھلی ایسکلیشن: کم از کم {level} | `reason.floor` |
| Raised to {level} because of an open escalation | کھلی ایسکلیشن کی وجہ سے {level} تک بڑھایا گیا | `reason.raised` |

## Lists, sorting and dates (21)

| English | Urdu (to check) | Key |
|---|---|---|
| Search this list | اس فہرست میں تلاش کریں | `list.search` |
| Sort by | ترتیب | `list.sort` |
| All | سب | `list.all` |
| {n} in the list | فہرست میں {n} | `list.count` |
| {n} of {total} shown | {total} میں سے {n} دکھائے گئے ہیں | `list.countOf` |
| Nothing matches the search and filters. | تلاش اور فلٹرز کے مطابق کچھ نہیں ملا۔ | `list.nothing` |
| More actions: {name} | مزید کارروائیاں: {name} | `list.more` |
| Press Enter on a row for its details. | تفصیل کے لیے کسی قطار پر Enter دبائیں۔ | `list.openHint` |
| Newest first | نئے پہلے | `sort.newest` |
| Oldest first | پرانے پہلے | `sort.oldest` |
| Name | نام | `sort.name` |
| Offer order | پیشکش کی ترتیب | `sort.offerOrder` |
| Earliest day | سب سے پہلا دن | `sort.earliestDay` |
| Queue order | قطار کی ترتیب | `sort.queueOrder` |
| Newest visit | تازہ ترین وزٹ | `sort.newestVisit` |
| Best match | بہترین مطابقت | `sort.found` |
| Today {time} | آج {time} | `when.today` |
| Yesterday {time} | کل (گزشتہ) {time} | `when.yesterday` |
| Tomorrow {time} | کل (آئندہ) {time} | `when.tomorrow` |
| Today | آج | `day.today` |
| Yesterday | گزشتہ کل | `day.yesterday` |

## Page texts (39)

| English | Urdu (to check) | Key |
|---|---|---|
| Search by name, MRN or doctor | نام، MRN یا ڈاکٹر سے تلاش کریں | `fd.waitlist.search` |
| Added | شامل کیا گیا | `waitlist.detail.added` |
| Time offered | پیش کردہ وقت | `waitlist.detail.offered` |
| Search by phone or reason | فون یا وجہ سے تلاش کریں | `fd.cb.search` |
| Status recorded | حالت درج ہوئی | `fd.cb.recordedAt` |
| Search by phone or text | فون یا متن سے تلاش کریں | `fd.outbox.search` |
| Message type | پیغام کی قسم | `fd.outbox.type` |
| Search by patient or reason | مریض یا وجہ سے تلاش کریں | `fd.queue.search` |
| Recorded actions | درج کارروائیاں | `fd.queue.recorded` |
| Search by name or MRN | نام یا MRN سے تلاش کریں | `fd.chat.search` |
| Search the messages | پیغامات میں تلاش کریں | `fd.messages.search` |
| Search these results | ان نتائج میں تلاش کریں | `fd.lookup.narrow` |
| View {name} | {name} کی تفصیل دیکھیں | `fd.lookup.openLabel` |
| Search by patient, MRN or doctor | مریض، MRN یا ڈاکٹر سے تلاش کریں | `fd.schedule.search` |
| Doctor | ڈاکٹر | `fd.schedule.doctor` |
| Specialty | شعبہ | `fd.schedule.specialty` |
| Day or week | دن یا ہفتہ | `fd.schedule.viewLabel` |
| Day | دن | `fd.schedule.view.day` |
| Week | ہفتہ | `fd.schedule.view.week` |
| Previous day | پچھلا دن | `fd.schedule.prev.day` |
| Previous week | پچھلا ہفتہ | `fd.schedule.prev.week` |
| Next day | اگلا دن | `fd.schedule.next.day` |
| Next week | اگلا ہفتہ | `fd.schedule.next.week` |
| Open this day | یہ دن کھولیں | `fd.schedule.openDay` |
| {booked} booked · {open} open | {booked} بُک · {open} خالی | `fd.schedule.dayCounts` |
| No clinic sessions this week. | اس ہفتے کلینک کا کوئی سیشن نہیں۔ | `fd.schedule.emptyWeek` |
| Search by patient or complaint | مریض یا شکایت سے تلاش کریں | `triage.search` |
| Review | جائزہ لیں | `triage.open` |
| Review: {name} | جائزہ لیں: {name} | `triage.openLabel` |
| Search by patient or reason | مریض یا وجہ سے تلاش کریں | `esc.search` |
| Search the visits | وزٹس میں تلاش کریں | `reviews.candidates.search` |
| Search the drafts | مسودوں میں تلاش کریں | `reviews.queue.search` |
| Safety check | حفاظتی جانچ | `reviews.filter.check` |
| Passed | کامیاب | `reviews.filter.passed` |
| Needs changes | تبدیلی درکار | `reviews.filter.blocked` |
| Review: {name} | جائزہ لیں: {name} | `reviews.openLabel` |
| Hide | چھپائیں | `reviews.hide` |
| Hide: {name} | چھپائیں: {name} | `reviews.hideLabel` |
| Search the results | نتائج میں تلاش کریں | `admin.q.search` |

## SMS template names (8)

| English | Urdu (to check) | Key |
|---|---|---|
| Visit summary ready | وزٹ کا خلاصہ تیار | `tpl.avs.ready_sms` |
| Booking confirmed | بکنگ کی تصدیق | `tpl.booking.confirmed_sms` |
| Booking cancelled | بکنگ منسوخ | `tpl.booking.cancelled_sms` |
| Booking moved | بکنگ کا وقت تبدیل | `tpl.booking.rescheduled_sms` |
| Appointment reminder | اپائنٹمنٹ کی یاد دہانی | `tpl.booking.reminder_sms` |
| Verification code | تصدیقی کوڈ | `tpl.identity.otp_code` |
| Waitlist offer | ویٹ لسٹ کی پیشکش | `tpl.waitlist.offer_sms` |
| Removed from the waitlist | ویٹ لسٹ سے ہٹایا گیا | `tpl.waitlist.removed_sms` |

## Triage answers (13)

| English | Urdu (to check) | Key |
|---|---|---|
| When it started | کب شروع ہوا | `intake.q.onset` |
| How bad it is now | اب کتنی شدت ہے | `intake.q.severity` |
| Long-term care or pregnancy | طویل مدتی علاج یا حمل | `intake.q.history` |
| Today | آج | `intake.a.onset.today` |
| 1 to 3 days ago | 1 سے 3 دن پہلے | `intake.a.onset.1_3_days` |
| 4 to 7 days ago | 4 سے 7 دن پہلے | `intake.a.onset.4_7_days` |
| More than a week ago | ایک ہفتے سے زیادہ پہلے | `intake.a.onset.over_week` |
| Mild | ہلکی | `intake.a.severity.mild` |
| Moderate | درمیانی | `intake.a.severity.moderate` |
| Severe | شدید | `intake.a.severity.severe` |
| No | نہیں | `intake.a.history.none` |
| Under long-term care | طویل مدتی علاج جاری ہے | `intake.a.history.long_term_care` |
| Pregnant | حاملہ | `intake.a.history.pregnant` |

## Services, states and codes (50)

| English | Urdu (to check) | Key |
|---|---|---|
| Database | ڈیٹا بیس | `svc.clinic-postgres` |
| Sessions and limits store | سیشن اور حدود کا اسٹور | `svc.clinic-valkey` |
| Clinic server | کلینک سرور | `svc.clinic-backend` |
| Web gateway | ویب گیٹ وے | `svc.clinic-gateway` |
| Link to the shared models | مشترکہ ماڈلز سے رابطہ | `svc.clinic-egress` |
| Speech to text | آواز سے متن | `svc.clinic-asr` |
| Text to speech | متن سے آواز | `svc.clinic-tts` |
| Own language model (4B) | اپنا لینگویج ماڈل (4B) | `svc.clinic-llm` |
| Own guard model (4B) | اپنا گارڈ ماڈل (4B) | `svc.clinic-guard` |
| Language model | لینگویج ماڈل | `svc.chat` |
| Search model | تلاش کا ماڈل | `svc.embed` |
| Ranking model | درجہ بندی کا ماڈل | `svc.rerank` |
| Shared models | مشترکہ ماڈلز | `svc.shared` |
| Answered with HTTP {n} | HTTP {n} جواب ملا | `code.http` |
| Answers queries | سوالات کا جواب دے رہا ہے | `code.select_1` |
| Answers | جواب دے رہا ہے | `code.ping` |
| No answer | کوئی جواب نہیں | `code.unreachable` |
| It served this page | یہ صفحہ اسی نے دیا | `code.serving_this_page` |
| Not checked yet | ابھی جانچا نہیں گیا | `code.not_checked` |
| The check failed | جانچ ناکام رہی | `code.check_failed` |
| The last check is too old | آخری جانچ بہت پرانی ہے | `code.dgx4_checks_stale` |
| From the model checks below | نیچے ماڈلز کی جانچ سے | `code.derived_from_dgx4_checks` |
| Off by default; started only with approval | بطورِ طے شدہ بند؛ صرف منظوری سے چلتا ہے | `code.off_by_default_rule_15` |
| As expected | توقع کے مطابق | `code.ok` |
| Unexpected number of models | ماڈلز کی تعداد توقع سے مختلف | `code.model_count` |
| Different model than expected | توقع سے مختلف ماڈل | `code.model_mismatch` |
| Different model files than expected | توقع سے مختلف ماڈل فائلیں | `code.root_mismatch` |
| Different version than expected | توقع سے مختلف ورژن | `code.version_mismatch` |
| Draft | مسودہ | `code.draft` |
| Approved | منظور شدہ | `code.approved` |
| Rejected | مسترد | `code.rejected` |
| Replaced by a newer version | نئے ورژن سے تبدیل | `code.superseded` |
| Withdrawn | واپس لیا گیا | `code.withdrawn` |
| Measured | ناپا گیا | `code.measured` |
| Passed the model guard | ماڈل گارڈ سے منظور | `code.model_guard` |
| Test data, not checked by the guard | آزمائشی ڈیٹا، گارڈ سے جانچا نہیں گیا | `code.seed_profile_unguarded` |
| Guard overridden by two people | دو افراد نے گارڈ کا فیصلہ بدلا | `code.guard_override_two_person` |
| Guard overridden by the owner | مالک نے گارڈ کا فیصلہ بدلا | `code.guard_override_single_owner` |
| Refused to answer | جواب دینے سے انکار | `code.refusal` |
| Refused and offered a nurse | انکار کر کے نرس کی پیشکش | `code.refusal_nurse` |
| Passed to staff | عملے کے سپرد | `code.handoff` |
| Asked again | دوبارہ پوچھا گیا | `code.reask` |
| Own language model server | اپنا لینگویج ماڈل سرور | `svc.clinic-chat` |
| Own search model server | اپنا تلاش کا ماڈل سرور | `svc.clinic-embed` |
| Own ranking model server | اپنا درجہ بندی کا ماڈل سرور | `svc.clinic-rerank` |
| Off: the shared models are used | بند: مشترکہ ماڈلز استعمال ہوتے ہیں | `code.standalone_profile_off` |
| Safe | محفوظ | `code.safe` |
| Unsafe | غیر محفوظ | `code.unsafe` |
| Controversial | متنازع | `code.controversial` |
| Error | خرابی | `code.error` |

## UI refresh 4: Plum, summary figures, red-flag tile (after `d428363`) (72)

Two of these replace older texts: `home.flags.waiting` and `fd.inbound.submit`.

| English | Urdu (to check) | Key |
|---|---|---|
| Send | بھیجیں | `fd.inbound.submit` |
| {open} open · {n} not yet actioned | {open} کھلے · {n} پر ابھی کارروائی نہیں ہوئی | `home.flags.waiting` |
| Plum | آلوچہ | `toggle.palette.plum` |
| under 1 min | 1 منٹ سے کم | `age.now` |
| {n} min | {n} منٹ | `age.min` |
| {n} h | {n} گھنٹے | `age.hour` |
| 1 day | 1 دن | `age.day` |
| {n} days | {n} دن | `age.days` |
| waiting {time} | {time} سے منتظر | `age.waiting` |
| {time} ago | {time} پہلے | `age.ago` |
| Waiting time | انتظار کا وقت | `age.label` |
| New today | آج کے نئے | `group.newToday` |
| Older | پرانے | `group.older` |
| View | منظر | `view.label` |
| List | فہرست | `view.list` |
| All entries | تمام اندراجات | `view.all` |
| By urgency | فوری نوعیت کے لحاظ سے | `view.byUrgency` |
| By doctor or specialty | ڈاکٹر یا شعبے کے لحاظ سے | `view.byDoctor` |
| Summary | خلاصہ | `stats.label` |
| Longest wait | سب سے طویل انتظار | `stats.longest` |
| From a chat | چیٹ سے | `stats.chats` |
| From a call | کال سے | `stats.calls` |
| Emergencies | ایمرجنسی | `stats.emergencies` |
| Overdue | تاخیر شدہ | `stats.overdue` |
| asked before today | آج سے پہلے کی درخواست | `stats.overdue.sub` |
| Chats with a red flag | ریڈ فلیگ والی چیٹس | `stats.redFlagChats` |
| With staff | عملے کے پاس | `stats.withStaff` |
| open one to hand it back | معاون کو واپس دینے کے لیے کھولیں | `stats.withStaff.sub` |
| With the assistant | معاون کے پاس | `stats.withAssistant` |
| Calls | کالز | `stats.callsNow` |
| High priority | زیادہ ترجیح | `stats.highPriority` |
| Free | خالی | `stats.free` |
| Sent today | آج بھیجے گئے | `stats.sentToday` |
| All messages | تمام پیغامات | `stats.allMessages` |
| Not assigned yet | ابھی کسی کے سپرد نہیں | `stats.unassigned` |
| Emergency or urgent | ایمرجنسی یا فوری | `stats.proposedHigh` |
| Need changes first | پہلے تبدیلی درکار | `stats.needChanges` |
| Visits without a summary | خلاصے کے بغیر وزٹس | `stats.noSummary` |
| Emergencies open | کھلی ایمرجنسیاں | `stats.openEmergencies` |
| Appointments today | آج کی اپائنٹمنٹس | `stats.apptsToday` |
| Chats today | آج کی چیٹس | `stats.chatsToday` |
| No-shows today | آج نہ آنے والے | `stats.noShowsToday` |
| Services up | چلتی ہوئی سروسز | `stats.servicesUp` |
| Models as expected | توقع کے مطابق ماڈلز | `stats.modelsMatch` |
| Templates in effect | نافذ ٹیمپلیٹس | `stats.templatesInEffect` |
| Guard overrides | گارڈ کے بدلے گئے فیصلے | `stats.guardOverrides` |
| Upcoming appointments | آنے والی اپائنٹمنٹس | `stats.upcoming` |
| Record: patient called | درج کریں: مریض کو کال کی گئی | `queue.recordCall` |
| Show details | تفصیل دیکھیں | `queue.details` |
| Add a patient | مریض شامل کریں | `fd.waitlist.addShort` |
| Recent recipients | حالیہ وصول کنندگان | `fd.inbound.recent` |
| Choose a number… | نمبر منتخب کریں… | `fd.inbound.recent.choose` |
| Fill in a reply | جواب بھریں | `fd.inbound.quick` |
| 1 — accept offer | 1 — پیشکش قبول | `fd.inbound.quick.1` |
| 2 — decline | 2 — انکار | `fd.inbound.quick.2` |
| {open} open · {n} not assigned yet | {open} کھلے · {n} ابھی کسی کے سپرد نہیں | `home.flags.unassigned` |
| Newest | تازہ ترین | `home.flags.newest` |
| Open Live queue | لائیو قطار کھولیں | `home.flags.openQueue` |
| Open Escalations | ایسکلیشنز کھولیں | `home.flags.openEscalations` |
| Not yet actioned — take over, assign or call | ابھی کارروائی نہیں ہوئی — بات سنبھالیں، سپرد کریں یا کال کریں | `home.flags.notActioned` |
| Action recorded — waiting for a clinician to close | کارروائی درج ہے — معالج کے بند کرنے کا انتظار | `home.flags.actioned` |
| Assigned to {name} — waiting for a clinician to close | {name} کے سپرد — معالج کے بند کرنے کا انتظار | `home.flags.assignedTo` |
| Not assigned yet — waiting for a clinician to close | ابھی کسی کے سپرد نہیں — معالج کے بند کرنے کا انتظار | `home.flags.notAssigned` |
| View: {patient} | دیکھیں: {patient} | `home.flags.view` |
| Chats you can hand back | چیٹس جو معاون کو واپس دی جا سکتی ہیں | `home.desk.taken` |
| Staff are not in any chat right now. | عملہ ابھی کسی چیٹ میں نہیں ہے۔ | `home.desk.taken.none` |
| Every open escalation has a clinician. | ہر کھلی ایسکلیشن کسی معالج کے سپرد ہے۔ | `home.clinical.unassigned.none` |
| Quick actions | فوری کام | `quick.label` |
| Book an appointment | اپائنٹمنٹ بک کریں | `quick.book` |
| Add to the waitlist | انتظار کی فہرست میں شامل کریں | `quick.waitlist` |
| Find a patient | مریض تلاش کریں | `quick.find` |
| Simulate an SMS reply | ایس ایم ایس جواب کی نقل | `quick.sms` |
