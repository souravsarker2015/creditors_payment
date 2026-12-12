# Roadmap, Learning roadmap, Learning তালিকা, চাকরি

## Roadmap — `roadmaps/`

কোড: [roadmap.py](../../apps/productivity/roadmap.py); JS `roadmap.js`

`Roadmap` → `RoadmapLane`, `RoadmapItem` (item বা milestone; `depends_on`, goal, project), `RoadmapUpdate`।

দৃশ্য: timeline, Now/Next/Later, তালিকা, value-effort।

- অগ্রগতি সংযুক্ত task থেকে (story point ওজনে), না থাকলে goal বা হাতে দেওয়া মান।
- গতি গত ২৮ দিনে → সম্ভাব্য শেষের তারিখ।
- স্বয়ংক্রিয় health (কেউ না বললে): সময় পার → off track; গতিতে পারবে না বা সময়ের চেয়ে ২৫ পয়েন্ট পিছিয়ে → at risk। কোনো মাপ না থাকলে "পিছিয়ে" বলা হয় না।
- template, duplicate, JSON import/export।

## Learning roadmap — `learning-roadmaps/`

কোড: [paths.py](../../apps/productivity/paths.py); JS `paths.js`

`LearningPath` → `PathNode` (step, topic, checkpoint, note); অবস্থা todo/learning/done/skipped; node থেকে task।

- JSON format `learning-roadmap` v1 (ChatGPT/Claude দিয়ে লেখানো যায়); outline text থেকেও।
- ready-made: backend, frontend, devops, data engineer, ML engineer, senior engineer ইত্যাদি ([learning_paths/](../../apps/productivity/learning_paths/))।
- সর্বোচ্চ ৬০০ node; স্থান না থাকলে নিজে layout।

## Learning তালিকা — `learning/`

`LearningItem`: বই, course, ভিডিও…; অবস্থা, অগ্রগতির একক, tag, goal।

## চাকরি খোঁজা — `jobs/`, `stories/`

কোড: [jobs.py](../../apps/productivity/jobs.py)

`JobApplication` (Wishlist → Applied → Screening → Interviewing → Offer → Accepted/Closed), `JobRound`, `Story` (STAR)।

- ১৪ দিন চুপ থাকলে follow-up মনে করায়; ৭ দিনের interview Today-তে।
- funnel: কত জবাব/interview/offer।
- বর্ণনার skill বনাম প্রশ্ন ব্যাংকের প্রস্তুতি।
- interview-তে জিজ্ঞাসিত প্রশ্ন ব্যাংকে ("Asked in interviews")।
- কোন competency-র story নেই; offer তুলনা।
