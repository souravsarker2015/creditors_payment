# API, CLI, Git webhook, Calendar feed, Tools, Import/Export

## ব্যক্তিগত API — `/work/api/v1/`

কোড: [rest.py](../../apps/productivity/rest.py)

- `Authorization: Bearer ftk_…`; token Settings থেকে তৈরি; সার্ভারে **কেবল SHA-256 hash** থাকে।
- মালিক যা পারেন ততটুকুই।
- JSON; `Accept: text/plain` দিলে terminal-উপযোগী লাইন।
- task চেনা যায় `T-42` বা `42` দিয়ে।

| path | কাজ |
|---|---|
| `me/` | পরিচয় |
| `tasks/`, `tasks/<ref>/` | তালিকা, তৈরি, বদল |
| `timer/` | শুরু/বন্ধ |
| `log/` | আজকের note-এ এক লাইন |
| `snippets/`, `standup/` | |

`/work/cli/ft` — `ft` command-এর script (এই সাইটের ঠিকানাসহ; গোপন কিছু নেই)।

## Git webhook — `/work/hooks/git/<token>/`

কোড: [dev.py](../../apps/productivity/dev.py)

- GitHub signature (`X-Hub-Signature-256`) বা GitLab token যাচাই।
- commit-এ `T-42` → task-এ মন্তব্য; `fixes T-42` → শেষ।
- PR/MR → link ও review (draft → progress); merge → done।
- branch নাম, commit বার্তা, PR বর্ণনা, release notes তৈরি।

## Calendar feed — `/work/feed/<token>.ics`

due task, reminder, day planner block, goal, পরীক্ষা, interview, job-এর পরের ধাপ, offer deadline, milestone। লম্বা গোপন token-ই চাবি (calendar app login করতে পারে না)।

> token-ভিত্তিক তিনটি URL কারো সাথে শেয়ার করা মানে access দেওয়া। token আবার তৈরি করলে পুরনোটি বাতিল।

## Share target — `share/`

এখন ফোনের Share আসে `core/share/`-এ (POST), সেখান থেকে link/text এই পাতার form-এ দেখানো হয়: [ফোন থেকে Share](../07-platform/share-from-phone.md)। GET `share/` রাখা আছে আগে install করা অ্যাপের জন্য।

ফোনের অন্য app থেকে শেয়ার করা link/text → task, note বা পড়ার তালিকায়।

## Dev tools — `tools/`

JSON, JWT, Base64, URL, timestamp, regex, cron, UUID, hash, diff, naming case, YAML, SQL, HTTP status, number base, chmod, lines। **সব ব্রাউজারেই** ([devtools.js](../../static/js/devtools.js)) — ডেটা সার্ভারে যায় না।

## Import

- Task: Todoist, Trello, Jira, Asana, ClickUp বা যেকোনো CSV / Excel শিট ([importer.py](../../apps/productivity/importer.py)); কলাম নাম থেকে চেনা; আগে preview; সর্বোচ্চ ২০০০ row।

## Export ও restore — `export/`

একটি zip: `data.json` + `media/` এবং note, snippet, diagram, flashcard সাধারণ ফাইল হিসেবে।

`restore()`:

- নতুন id দিয়ে **যোগ করে**, বিদ্যমান কিছু মোছে না।
- একই tag, category, journal দিন, habit check থাকলে রাখে; settings backup-এরটি বসে।
- token কখনো ফাইলে যায় না।
- তৈরি/বদলের সময় আসলটিই থাকে; লেখার ভেতরের id relink হয়।
- দ্বিতীয় চলমান timer তৈরি হয় না।

আরও: [backup-restore](../07-platform/backup-restore.md)।
