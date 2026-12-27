# Productivity অংশ

URL: `/work/` (namespace `work`) — কোড: [apps/productivity/](../../apps/productivity/)

Time tracker, task, focus, note, পড়াশোনা, interview প্রস্তুতি, roadmap, চাকরি খোঁজা এবং developer টুল।

## ডক

| বিষয় | ডক |
|---|---|
| Task, project, sprint, template | [tasks.md](tasks.md) |
| Time tracker, focus, invoice, report | [time-focus-reports.md](time-focus-reports.md) |
| Today, সপ্তাহ, day planner, journal, habit, goal, email | [planning-habits-journal.md](planning-habits-journal.md) |
| Note ও Reader | [notes-and-reader.md](notes-and-reader.md) |
| Diagram | [diagrams.md](diagrams.md) |
| Flashcard, exam note, interview prep | [study.md](study.md) |
| Roadmap, learning roadmap, চাকরি | [roadmaps-and-jobs.md](roadmaps-and-jobs.md) |
| API, `ft` CLI, Git webhook, calendar feed, tools, import/export | [developer-and-data.md](developer-and-data.md) |

## Access

সব view `@work_required` ([access.py](../../apps/productivity/access.py)) — dashboard code `productivity` থাকতে হবে (superuser সবসময়)। ব্যতিক্রম token-ভিত্তিক তিনটি পথ: calendar feed, Git webhook, `api/v1/` — সেগুলোও `can_use` যাচাই করে।

## উপরের বার ও "All" বাক্স (২৮ ডিসেম্বর ২০২৬)

সব পাতা [nav.py](../../apps/productivity/nav.py)-র `GROUPS`-এ; নতুন পাতার একটি লাইন সেখানে, আর তালিকা/অঙ্কের পাতা হলে `AREA.pages`-এও। লেখা, আঁকা, পড়া, ফোকাস ও পরীক্ষার পাতায় বার নেই। নিয়ম: [page-bar.md](../07-platform/page-bar.md)।

## মূল নিয়ম

1. প্রতিটি রেকর্ড `owner`-এর; সব query `owner=request.user` (বা parent-এর owner)। শেয়ার করা ডেটা নেই।
2. JSON endpoint ([api.py](../../apps/productivity/api.py)) — প্রতিটি পরিবর্তন POST এবং offline key (`_ft_key`) বহন করে, যাতে নেটওয়ার্ক ছাড়া করা কাজ পরে **একবারই** সেভ হয়।
3. ফোন থেকে পাঠানো সময় কেবল গত ১৪ দিনের মধ্যে ও ভবিষ্যৎ নয় হলে গ্রহণ।
4. **নতুন model** যোগ করলে backup/export/import-এ নিজে থেকে আসে (`core/personal_backup.owned_models`); তবু round-trip টেস্ট, note/JSON-এর ভেতরের id (`core/relink.py`) এবং বাদ দেওয়ার গোপন ঘর (`KEYS`) যাচাই করুন।
5. পেজের JS `static/js/`-এ (work.js, drawing.js, diagrams.js, exam.js, prep.js, reader.js, writing.js, devtools.js …)।

## টেস্ট

[apps/productivity/tests/](../../apps/productivity/tests/)
