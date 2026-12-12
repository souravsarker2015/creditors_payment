# Task, Project, Sprint

কোড: [models.py](../../apps/productivity/models.py), [services.py](../../apps/productivity/services.py), [copying.py](../../apps/productivity/copying.py), [sprints.py](../../apps/productivity/sprints.py), [activity.py](../../apps/productivity/activity.py)

URL: `tasks/`, `projects/`, `sprints/`, `templates/`

## মডেল

`Project`, `Tag`, `Task`, `ChecklistItem`, `TaskActivity` (ইতিহাস ও মন্তব্য), `TaskFile`, `TaskTemplate`, `SavedView`, `Sprint`।

`Task`-এর সংযোগ: project, parent (subtask), `blocked_by`, sprint, tags, goal, roadmap item, learning path node, উৎস note।

## Quick add — এক লাইনে task (`parse_quick`)

| লেখা | অর্থ |
|---|---|
| `#tag`, `@project` | tag, project (`#482` শিরোনামে থাকে) |
| `!high`, `!1`–`!4`, শেষে `p1`–`p4` | priority (`p1` সবচেয়ে জরুরি; `!1` সবচেয়ে কম) |
| `~30m`, `~2h` | estimate |
| `*` | My Day |
| `today`, `friday`, `+3d`, তারিখ | due |
| `at 3pm` | reminder |
| `every week`, `every mon, thu`, `every! month` | repeat (`!` = শেষ করার দিন থেকে গোনা) |
| `snooze:fri` | ওই দিন পর্যন্ত আড়াল |
| `fix(auth): …`, `feat: …` | ধরন (ও tag) |
| `3pt` / `5sp` | story point |
| URL | task-এর link |

## নিয়ম

- **subtask এক স্তরই।**
- blocker চক্র তৈরি করতে পারে না (`can_block`)।
- `set_done`: খোলা subtask-ও শেষ; চলমান timer বন্ধ; উৎস note-এর লাইন tick; repeat হলে পরের task (checklist, tag, reminder-সহ) তৈরি।
- "Weekdays" repeat ব্যবহারকারীর কর্মদিন মানে (`WorkSettings.work_days`-এর ডিফল্ট `60123`, অর্থাৎ রবি–বৃহস্পতি; সেটিংসে বদলযোগ্য)।
- bulk কাজ: done, myday, tomorrow, due, project, priority, status, sprint, delete (Recently deleted-এ)।
- ইতিহাস: title, status, kind, priority, points, তারিখ, project, goal, sprint, estimate, waiting_for বদল নিজে থেকে রেকর্ড; due সরলে reminder সাথে সরে; project বদলালে subtask সাথে যায়।
- সংযুক্ত ফাইল: প্রতি ফাইল ২০ MB, প্রতি task ৫০টি; কেবল মালিক দেখেন।

## Today তালিকা

My Day-তে বাছা, চলমান, আজ due বা দেরি। ক্রম: চলমান → priority → due → order। গত সপ্তাহের অসমাপ্ত "leftovers"। পরিকল্পিত estimate বনাম দৈনিক লক্ষ্য (`capacity`)।

## Sprint

নির্দিষ্ট সময় (ডিফল্ট ১৪ দিন), burndown, বন্ধ করলে বাকি task পরের sprint বা backlog-এ; সারাংশ থেকে velocity। retrospective-এর `- [ ]` লাইন task হয়।

## Template ও কপি

কপিতে বর্ণনা থাকে (notes, priority, estimate, tag, checklist untick, subtask), ঘটনা নয় (সময়, মন্তব্য, done)। template-এ তারিখ "ব্যবহারের N দিন পর" হিসেবে রাখা। পুরো project খোলা কাজসহ কপি করা যায়।
