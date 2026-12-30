# Note ও Reader

URL: `notes/`, `read/…`, `highlights/` — কোড: [services.py](../../apps/productivity/services.py), [linked.py](../../apps/productivity/linked.py), [note_history.py](../../apps/productivity/note_history.py), [notes_import.py](../../apps/productivity/notes_import.py), [reading.py](../../apps/productivity/reading.py), [highlights.py](../../apps/productivity/highlights.py); JS: `work.js`, `writing.js`, `notes-board.js`, `reader.js`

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

- অধ্যায় একটাই হলে নিচের "1 / 1" তীর দেখানো হয় না।

## হাইলাইট (৩১ ডিসেম্বর ২০২৬)

হাইলাইট থাকে লেখার ভেতরেই: `==শব্দ==` (হলুদ) বা `=={green}শব্দ==` (green, blue, pink, purple)। আলাদা কোনো টেবিল নেই, তাই backup, export, Obsidian সবখানে সাথে যায়।

**কোথায় করা যায়:** note-এর View ও Preview, Reader (note, category-র বই, exam বিষয়), exam-এর বিষয় ও Overview পাতা, আর review-এ উত্তর দেখার সময়। Reader-এ আগে কাজ করত না (`reader.js` কখনো `Work.highlightable` ডাকত না)।

**তিনভাবে:**

1. শব্দ বেছে ছোট বার থেকে রং (Ctrl+Shift+H: শেষ রং)। এক সাথে কয়েক অনুচ্ছেদ, তালিকার লাইন, টেবিলের ঘর, এমনকি কয়েক উত্তর বাছলেও হয়: প্রতিটি লাইন ও ঘর নিজের দাগ পায়, Undo এক ধাপ।
2. **কলম** (`Work.pen`, `data-hl-pen` থাকা যেকোনো বোতাম, H): চালু থাকলে বাক্যে চাপ দিলেই হাইলাইট, আবার চাপ দিলে ওঠে। মাউসে টেনে ছাড়লে সাথে সাথে হাইলাইট। বাক্য ভাগ করে `Intl.Segmenter` ("।" সহ)। Esc আগে খোলা বার বন্ধ করে, তারপর কলম রাখে, তার পরের Esc নোট বন্ধ করে। কলমের বোতামটা আর দেখা না গেলে (নোট বন্ধ, Write-এ ফেরা) কলম নিজে থেকেই বন্ধ হয়।
3. আগের হাইলাইটে চাপ: অন্য রং, তুলে ফেলা, কপি, বা **ফ্ল্যাশকার্ড** (উত্তর = ওই শব্দ, প্রশ্ন = ওপরের heading বা পরীক্ষার প্রশ্ন; ডিফল্ট deck "My cards")।

**কোড (`work.js`):**

- `hlMask` — একই দৈর্ঘ্যের লেখা, যেখানে code, সূত্র, লিংকের ঠিকানা ও tag ঢাকা; `HL_RE` এর ওপর চলে। `highlights.py`-এর `_mask`/`spans` একই নিয়ম: **একটা বদলালে অন্যটাও বদলাতে হবে।**
- `hlText` — Markdown থেকে আঁকা অক্ষরগুলো আর প্রতিটির জায়গা; `hlPlace` বাছা অক্ষর থেকে Markdown-এর জায়গা বের করে, `code`/**bold**/লিংক মাঝখানে কাটে না।
- `hlApply` — দাগ বসায়; লাইন বা টেবিলের ঘর পার হয় না। ` ``` ` block হাইলাইট হয় না।
- `hlWrite` — note-এ শুধু বদলানো অংশ আবার আঁকে (`liveChanged`)।

**Reader-এ সেভ:** `api/reading/mark/` (`views_reading.reading_mark`) — `was` → `now`। হাইলাইট বাদ দিলে দুটো এক না হলে 400, তাই এই পথে অন্য কিছু বদলানো যায় না। লেখা অন্য কোথাও বদলে গেলে 409, কিছু লেখা হয় না। আগের লেখা History-তে থাকে।

**exam অধ্যায়:** `exam_chapters` প্রতিটি উত্তরের লাইন জানায় (`answers: [{id, from, to, line, q}]`); Reader প্রতিটি উত্তর আলাদা বাক্সে (`.rd-ans`) আঁকে। উত্তরের নিজের heading এখন আর section গোনা হয় না, আর "Quiz me" পুরো উত্তর ঢাকে (আগে heading-এর নিচের অংশ দেখা যেত)।

**দেখা:** Reader-এর Contents-এ Highlights ট্যাব (রং ধরে, কপি)। **My highlights** পাতা (`highlights/`): সব note ও exam উত্তরের হাইলাইট, খোঁজা, রং, Markdown ডাউনলোড, দিনে কয়েকটা আবার পড়া (নিচে; বন্ধ থাকলে শুধু একটা "One to remember today")। প্রতিটি লিংক `?hl=<কততম>` (exam-এ `?q=<id>&hl=`) দিয়ে ঠিক সেই জায়গায় খোলে। পাতায় সর্বোচ্চ ৩০০টি (`SHOW_MOST`), বাকি খুঁজে বা ডাউনলোডে। archived ও template বাদ।

### হাইলাইটে নিজের ভাবনা (৩১ ডিসেম্বর ২০২৬)

CriticMarkup-এর মতো, হাইলাইটের ঠিক পরে: `==শব্দ=={>>কেন জরুরি<<}`। এটাও লেখার ভেতরে, তাই আলাদা টেবিল নেই।

- হাইলাইটে চাপ দিলে বারে ভাবনাটা দেখা যায়, বুদবুদের বোতামে লেখা/বদলানো/তোলা (`Work.hl.askThought`)। শব্দ বেছেও একবারে হাইলাইট + ভাবনা। My highlights আর আবার পড়ার পাতা থেকেও (`api/highlights/`, action `think`; লেখা বদলে গেলে 409)।
- আঁকার সময় শব্দের ভেতরে আসে না: `<mark data-note>`, পাশে ছোট চিহ্ন; ছাপলে বন্ধনীতে। রং বদলালে ভাবনা থাকে; দুটো হাইলাইট জুড়লে ভাবনাও " · " দিয়ে জোড়ে; দাগ তুললে ভাবনাও যায় (Undo আছে)।
- সর্বোচ্চ ৫০০ অক্ষর, এক লাইন; `<<}` আর `|` নিরাপদ অক্ষরে বদলায় (`tidy_thought` = `hlTidy`)। **`_mask` ও `hlMask` আগে ভাবনা ঢাকে**, নইলে তার `$` বা `` ` `` বাইরের লেখা নষ্ট করত।
- কার্ডের লেখা, email, search-এর টুকরো, শোনা, শব্দ গোনা: `without_thoughts`/`plain_line` ভাবনা বাদ দেয়। To-do থেকে task বানালে নামে যায় না, নোটে থেকে যায়।

### হাইলাইট আবার পড়া — `highlights/revise/` (৩১ ডিসেম্বর ২০২৬)

দিনে কয়টা: `WorkSettings.highlights_a_day` (ডিফল্ট ৫, ০ = বন্ধ), Settings-এ বা My highlights-এর নিচে।

- `highlights.revision`: আগে যেগুলোর দিন এসেছে, তারপর কখনো না দেখা কয়েকটা; সারাদিন একই তালিকা। exam-এর হাইলাইট আগে প্রশ্নটা দেখায়।
- "I remember it" → ৩, ৭, ১৬, ৩৫, ৭৫, ১৫০ দিন পরে; "Again tomorrow" → কাল; "Leave it out" → আর আসে না (সব একসাথে ফেরানো যায়)। Undo এক ধাপ করে (`HighlightReview.before`)।
- `HighlightReview` (note বা answer + `key`): `key` হলো শব্দগুলোর hash (`key_of`), রং/bold/ভাবনা বদলালে একই থাকে; শব্দ বদলালে নতুন করে শুরু।
- আজ পাতায় (Today) আর সকালের email-এ কয়টা বাকি তা দেখায়। শুধু হাইলাইটের জন্য email যায় না।

### হাইলাইট শোনা (৩১ ডিসেম্বর ২০২৬)

My highlights-এ Listen (এখন যা দেখানো হচ্ছে সব, ছাঁকনি সহ) বা একটা সারি থেকে; Reader-এর Highlights ট্যাবেও। `Speak.player` (`speech.js`): আগে/পরে, গতি, থামা, বারবার; কণ্ঠ ও গতি Reader-এর Aa থেকে। শিরোনাম বা প্রশ্ন বদলালে সেটা একবার পড়ে, ভাবনাও পড়ে। শোনার সময় স্ক্রিন জেগে থাকে (`Speak.awake`, Wake Lock), কারণ ফোনের স্ক্রিন নিভলে ব্রাউজার কণ্ঠ থামায়। **স্ক্রিন বন্ধ রেখে শোনা যায় না।**

Test: `tests/test_highlights.py`, `tests/test_highlight_thoughts.py`।

## Snippet — `snippets/`

ভাষাসহ code টুকরো ও tag।
