# Note ও Reader

URL: `notes/`, `read/…` — কোড: [services.py](../../apps/productivity/services.py), [linked.py](../../apps/productivity/linked.py), [note_history.py](../../apps/productivity/note_history.py), [notes_import.py](../../apps/productivity/notes_import.py), [reading.py](../../apps/productivity/reading.py); JS: `work.js`, `writing.js`, `notes-board.js`, `reader.js`

## মডেল

`Note`, `NoteCategory` (নিজস্ব গাছ), `NoteImage`, `NoteVersion`, `Snippet`, `ReadingProgress`, `ReadingDay`।

## Note-এর বৈশিষ্ট্য

- Markdown। শিরোনাম না থাকলে প্রথম অর্থপূর্ণ লাইন।
- `#hashtag` (বাংলা সহ; C-র `#include` ও hex রং বাদ)।
- `[[শিরোনাম]]`, `[[শিরোনাম#অংশ]]`, `![[…]]` embed; backlink; unlinked mention এক ক্লিকে link।
- ` ```tasks ` block — ফিল্টার দেওয়া task তালিকা note-এর ভেতরেই tick করা যায়।
- `- [ ]` লাইন থেকে task; task শেষ হলে লাইন tick (দুদিকেই)।
- template-এর `{{date}}`, `{{time}}`, `{{weekday}}`, `{{week}}`।
- ছবি paste/drop — কেবল মালিক দেখেন।
- Today note, দ্রুত note (`quicknote.js`)।

## History

লেখার সময় নির্দিষ্ট বিরতিতে (ডিফল্ট ১০ মিনিট) কপি। রাখা হয়: গত ৭ দিনের সব, ৩০ দিন পর্যন্ত দিনে একটি, তারপর সপ্তাহে একটি; ডিফল্ট ২ মাস (note বা সেটিংস থেকে ১–১২০)। pin করা কপি কখনো মোছে না। দুই জায়গায় একসাথে লেখা হলে কপি রেখে দেওয়া হয় — **লেখা হারায় না**। লাইন ও শব্দ ধরে diff।

## Import

`.md`/`.txt`/`.zip` (Obsidian, Bear, Notion)। সীমা: ২০০০ ফাইল, প্রতি ১ MB, মোট ৩০ MB। একই শিরোনাম ও লেখা থাকলে বাদ।

## Reader

note category বা exam subject = বই; note বা অধ্যায় = chapter।

- পড়ার আনুমানিক সময়, কোথায় থামলেন, "Continue reading"।
- ২৪০০ শব্দের (≈১২ মিনিট) বেশি হলে heading ধরে ভাগ।
- দিনে ১০ মিনিট লক্ষ্য ও streak; অধ্যায় শেষে এক লাইনের takeaway।
- এক রিপোর্টে সর্বোচ্চ ১২০ সেকেন্ড যোগ হয় (খোলা ট্যাব ঘণ্টার পর ঘণ্টা গোনা হয় না)।

## Snippet — `snippets/`

ভাষাসহ code টুকরো ও tag।
