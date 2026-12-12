# পরিকল্পনা, Habit, Journal, Goal, Dashboard, Email

## পরিকল্পনা পাতা

| URL | কাজ |
|---|---|
| `""` | Today |
| `plan/week/` | সাত দিনের task (My Day, নাহলে due), পরিকল্পিত বনাম tracked, backlog |
| `plan/` | day planner (time blocking, ১৫ মিনিটের ঘর); "Fill my day" অপরিকল্পিত task গুরুত্ব অনুযায়ী বসায় |
| `calendar/` | task ও অন্যান্য তারিখ |
| `review/` | সময়কালের পর্যালোচনা (markdown সহ) |
| `wrap-up/` | দিন শেষ করা |

## Habit — `habits/`

`Habit` + `HabitCheck` (দিনে একটি)।

- নির্দিষ্ট দিনে, অথবা "সপ্তাহে N বার"।
- সংখ্যার লক্ষ্য থাকলে পরিমাণ ≥ target হলেই done।
- streak: N-বার habit-এ টানা সপ্তাহ, অন্যথায় টানা due দিন; সপ্তাহ শুরু সোমবার।

## Journal — `journal/`

দিনে একটি: plan, wins, blockers, notes, mood, energy। "এই দিনে আগে", লেখার streak, mood-এর ধারা। blocker লাইনগুলো standup-এ যায়।

## Standup

শেষ কর্মদিনে শেষ করা task ও tracked সময় + Git কাজ, আজকের তালিকা, blocker ও "কার অপেক্ষায়"।

## Goal — `goals/`

বড় লক্ষ্য (ক্ষেত্র, অবস্থা, মান বা ধাপ `GoalStep`)। task, learning item, roadmap item সংযুক্ত হয়; অগ্রগতি সেখান থেকে।

## Dashboard — `dashboard/`

৭/৩০/৯০ দিন, আগের সমান সময়ের সাথে: সময়, focus, task, পড়া, practice, habit, note, mood; heatmap; সর্বোচ্চ তিনটি পরামর্শ।

## ইমেইল ([emails.py](../../apps/productivity/emails.py))

সব opt-in:

| ইমেইল | কখন |
|---|---|
| "Your day" | কর্মদিনে, দিন শুরুর সময়ে, একবার |
| Task reminder | `remind_at` হলে, একবার; ৩ ঘণ্টার বেশি পুরনো হলে পাঠায় না |
| Progress | ৩ দিন পরপর, Dashboard খুললে |

`python manage.py send_work_emails` — নিয়মিত scheduler থেকে চালাতে হয় (server-এ always-on worker নেই)।

## Settings — `settings/`

`WorkSettings` (এক ব্যবহারকারীর একটি): দৈনিক লক্ষ্য, কর্মদিন, সপ্তাহ শুরু, focus, শব্দ, দিনের শুরু/শেষ, WIP সীমা, পড়ার লক্ষ্য, invoice তথ্য, ইমেইল, পরীক্ষার তারিখ, note history, token।
