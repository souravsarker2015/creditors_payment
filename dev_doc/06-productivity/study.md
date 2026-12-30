# Flashcard, Exam note, Interview prep

কোড: [cards.py](../../apps/productivity/cards.py), [exam.py](../../apps/productivity/exam.py), [prep.py](../../apps/productivity/prep.py), [prep_packs.py](../../apps/productivity/prep_packs.py), [patterns.py](../../apps/productivity/patterns.py)

## Spaced repetition (সবখানে একই নিয়ম — `cards.next_state`)

| উত্তর | শেখার পর্যায়ে | শেখা কার্ডে |
|---|---|---|
| Again (1) | আজই আবার | আবার শুরু, ease −০.২ |
| Hard (2) | আজই আবার | interval × ১.২, ease −০.১৫ |
| Good (3) | ১ দিন | interval × ease (≈২.৫) |
| Easy (4) | ৪ দিন | interval × ease × ১.৩, ease +০.১৫ |

ন্যূনতম ease ১.৩; ২১ দিন+ ব্যবধান = "শেখা/mastered"; এক session-এ সর্বোচ্চ ২০০ কার্ড। শেষ উত্তর undo করা যায়।

## Flashcard — `cards/`

`Deck`, `Card`, `CardReview`। দৈনিক নতুন কার্ডের সীমা (deck প্রতি); suspend ও archive বাদ। text, note, mind map থেকে কার্ড তৈরি।

## Exam note — `exam/`

`ExamSubject`, `ExamCategory`, `ExamNote`, `ExamNoteVersion`। বিষয়ভিত্তিক প্রশ্ন-উত্তর, অধ্যায়, পরীক্ষার তারিখ, review ও download।

উত্তর হাইলাইট করা যায় Reader, বিষয়, Overview ও review-এ, কলম দিয়েও; নিয়ম [notes-and-reader.md](notes-and-reader.md)-এর "হাইলাইট" অংশে।

paste করা তালিকা থেকে প্রশ্ন পড়া হয়: `Q:/A:` (বাংলা `প্রশ্ন/উত্তর` সহ), tab দিয়ে দুই কলাম, Markdown heading, নম্বর, bold লাইন, Anki export।

**Excel ফাইল (৩০ ডিসেম্বর ২০২৬):** "Paste a list"-এর "Open a file"-এ `.xlsx`-ও দেওয়া যায়, টেনে এনেও ছাড়া যায়। সার্ভার (`api/exam/file/`, `exam.from_sheet`) প্রথম শিটটা `Q:/A:` লেখায় বদলে বাক্সে বসায়, **কিছু সেভ করে না**: দেখে তারপর যোগ করতে হয়। কলামের নাম থাকলে (question, answer, chapter, section বা বাংলায়) সেই মতো, না থাকলে প্রথম দুই কলাম। সীমা 2 MB, ইন্টারনেট লাগে।

### পরীক্ষার দিন গোনা পরিকল্পনা — `exam/<pk>/plan/` (৩১ ডিসেম্বর ২০২৬)

তারিখ দিলে যা বাকি তা বাকি দিনে ভাগ হয় (`exam.plan`)। **কিছু সেভ হয় না, প্রতিদিন নতুন করে হিসাব:** একদিন বাদ গেলে বাকি দিনে ভাগ হয়ে যায়।

- আজকের ভাগ = ⌈(বাকি + আজ শেখা) ÷ শেখার দিন⌉ − আজ শেখা; সাথে আজ যেগুলো আবার দেখার (`due_on`)। আগে দুর্বলগুলো (যা পারেননি, বেশিবার মিস আগে), তারপর না দেখা, বিষয়ের ক্রমে।
- শেষ দিনগুলো সব একবার দেখার জন্য: ১৪+ দিন থাকলে ২, ৩+ থাকলে ১ (`last_looks`); পরীক্ষার আগের দিন সবসময় সব।
- দিনে ৪০টার বেশি নতুন হলে (`TOO_MANY`) বলে দেয়, আর তারা দেওয়াগুলো আগে ধরতে বলে।
- review-এ `?which=plan` = আজকের ভাগ; ভাগ শেষ বা তারিখ না থাকলে "Today"।
- বিষয়ের পাতা, Exam notes, Today আর সকালের email-এ আজকের ভাগ (৬০ দিনের মধ্যের পরীক্ষা, `exam.plans`)। তারিখ না থাকলে দেওয়ার লিংক।

Test: `tests/test_highlight_thoughts.py` (`PlanTests`)।

## Interview prep — `prep/`

`PrepTopic` → `PrepSection` → `Question`; `PrepExam`, `PrepAttempt`।

- ধরন: multiple choice (অ্যাপ নিজে মার্ক করে), short/code/long (নিজে model answer মিলিয়ে)।
- প্রশ্নের নম্বর topic কোড ও section অনুযায়ী (যেমন `PY-3.2`)।
- সময়বাঁধা mock exam (সর্বোচ্চ ১০০), practice queue (১০০)।
- readiness: mastered / learning / weak।
- starter pack (ইচ্ছাকৃতভাবে ইংরেজিতে), import/export, printable sheet।

## Coding patterns — `prep/patterns/`

নিজস্ব টেবিল নেই: সমাধান করা প্রতিটি সমস্যা "Coding problems" topic-এর প্রশ্ন, pattern অনুযায়ী section; ফলাফল (নিজে / hint / পারিনি) থেকে কবে আবার আসবে।
