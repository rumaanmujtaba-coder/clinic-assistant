"""Context cues and common words for drug-name correction (Phase 14, draft ADR §3).

- CONTEXT cues: dose units, dosage forms and medicine words near a candidate make it more
  likely to be a drug name. A fuzzy match is only *replaced* with a cue nearby (or when it is a
  near-exact misspelling of a long name); otherwise it is at most *flagged*.
- COMMON words: ordinary English / Roman Urdu / Urdu words that sound like drug names
  ("glucose", "pain", "rai se", "pan", "copper" ~ Keppra, "rescue" ~ Risek): a hand list plus
  every word seen at least twice in the synthetic TRAIN scripts (never dev or test). A span
  made only of common words is NEVER replaced, whatever the context; with a cue it is flagged
  for a human, without one it is left alone.

Both lists are matched after `services.safety.normalise.fold` (Latin phonetic folding, Urdu
letter variants), so spellings like "tablet" / "tablit" or "دوائی" / "دوای" meet.
"""

from __future__ import annotations

from pathlib import Path

from services.safety.normalise import fold

_TRAIN_WORDS = Path(__file__).with_name("common_words_train.txt")

_CONTEXT_RAW = """
mg mgs milligram milligrams milligramme mcg microgram micrograms ml mls millilitre milliliter
gram grams iu unit units puff puffs drop drops
tablet tablets tab tabs tablit capsule capsules cap caps syrup syrups suspension injection
injections inj drip cream ointment gel inhaler pump spray sachet sachets lotion
goli golian goliyan goliyaan dawai dawaai dawa dawaa dawaiyan medicine medicines medication
medications prescription prescriptions prescribed refill dose doses dosage pharmacy chemist
painkiller painkillers antibiotic antibiotics
ملیگرام مائیکروگرام
گولی گولیاں گولیوں ٹیبلٹ ٹیبلیٹ کیپسول کیپسل سیرپ شربت انجکشن ٹیکہ ڈرپ کریم ڈراپس قطرے
دوائی دوائیں دوا دوائیاں ادویات نسخہ ڈوز خوراک پرسکرپشن فارمیسی میڈیسن
"""

_COMMON_RAW = """
a an the and or but if of to in on at by for with from up down out over about into than then
is are was were be been being am do does did done have has had having will would can could
should may might must shall not no yes ok okay please thank thanks hello hi sorry
i me my mine we us our you your he him his she her it its they them their this that these
those there here what which who whom whose when where why how all any some each every both
one two three four five six seven eight nine ten hundred thousand first second last next
day days week weeks month months year years today tomorrow yesterday morning evening night
time times now later soon again also only just very much more most less little lot
doctor doctors nurse clinic hospital appointment booking book slot pain fever cough cold
blood pressure sugar glucose diabetes test tests report reports water food meal breakfast
lunch dinner sleep head chest stomach back leg arm eye ear nose throat skin heart kidney
liver rice tea milk salt sweet pan pen pin panel pound panda polo rise rose risk riser
take taking took taken give given gave get got go going went come coming came need needed
want like feel feeling felt said say tell told ask asked know think see seen help call
mother father son daughter brother sister wife husband child children baby family friend
store shop medical stock available ready pickup pick home work school office name number
hai hain ka ki ke ko mein main mujhe mera meri mere kal aaj nahi nahin kya se aur bhi raha
rahi rahe ho hua hui tha thi the sath wala wali wale kuch bohat bahut abhi pehle baad ammi
abbu beta beti bacha saans dard bukhar ji jee haan han acha accha theek thik sahab sahib
sahiba dafa din raat subah shaam dopahar hafta hafte mahina saal ghar paani pani khana
khane roti chai doodh namak cheeni sar pait pet seena sina jism kamar ankh kaan naak gala
jo wo woh yeh ye is us un in kis kab kahan kaise kyun koi kuchh sab sirf phir lekin magar
agar to toh par per tak liye lie wajah zyada kam thoda thodi ek do teen chaar char paanch
che saat aath nau das sau hazar lena leni lene le li liya dena deni de di diya karna karni
kar kiya hona hoga hogi gaya gayi rai raay rahe available confirm problem follow refill report
میں نے کے کی کا کو سے پر تک اور یا ہے ہیں تھا تھی تھے ہو ہوا ہوئی ہوں گا گی گے جی ہاں نہیں نہ
کیا کب کہاں کیسے کیوں کون کونسی کوئی کچھ سب صرف پھر لیکن مگر اگر تو بھی ابھی پہلے بعد آج کل
مجھے میرا میری میرے ہم ہمارا آپ آپکا آپ کا وہ یہ اس اُس ان جو جب جس لیے لئے ساتھ والا والی
ڈاکٹر صاحب صاحبہ کلینک ہسپتال وقت دن رات صبح شام دوپہر ہفتہ ہفتے مہینہ سال گھر پانی کھانا
کھانے ناشتہ چائے دودھ نمک چینی سر پیٹ سینہ سینے درد بخار کھانسی نزلہ زکام خون شوگر
بلڈ پریشر پین رائے راے سارا سارے پوچھنا بتانا لینا لینی لینے دینا دینی کرنا کرنی ہونا
لکھ لکھا لکھی دی دیا دیں باہر اندر پاس ٹھیک طبیعت بارے بات اپائنٹمنٹ بکنگ نام پڑے پڑے گی
ایک دو تین چار پانچ چھ سات آٹھ نو دس سو ہزار امی ابو بیٹا بیٹی بچہ بچے بھائی بہن
کون سی کونسی کی کے پاس
اویلیبل ایویلیبل اویلیبل کنفرم بوکنگ پوائنٹ منٹ اپوائنٹمنٹ ریپورٹ رپورٹ ٹیسٹ ٹائم سلاٹ
فرائیڈے فرائیڈی منڈے سنڈے ٹیوزڈے پروبلم پرابلم پلیز اوکے سوری تھینک تھینکس ہیلو ڈیٹ
فالو اپ ریفل کلینک کلیرک نرس سٹاف پرسکرپشن میڈیکل سٹور اسٹور شاپ ہوم بیک ورک
"""

# Multi-word cues (a word like "جی" alone is "yes", only "ایم جی" is a unit).
_CONTEXT_PHRASES_RAW = (
    "ایم جی", "ملی گرام", "ایم ایل", "ملی لیٹر", "medical store", "میڈیکل سٹور",
    "میڈیکل اسٹور", "ایم جیز",
)  # fmt: skip

CONTEXT_CUES: frozenset[str] = frozenset(fold(w) for w in _CONTEXT_RAW.split())
CONTEXT_PHRASES: frozenset[tuple[str, ...]] = frozenset(
    tuple(fold(w) for w in p.split()) for p in _CONTEXT_PHRASES_RAW
)
# Hand list above + ordinary words seen in the TRAIN scripts (build_drugname_vocab.py)
COMMON_WORDS: frozenset[str] = frozenset(fold(w) for w in _COMMON_RAW.split()) | frozenset(
    w for w in _TRAIN_WORDS.read_text(encoding="utf-8").splitlines() if w and not w.startswith("#")
)
