# পছন্দ ও ব্যবহারকারী ব্যবস্থাপনা

## `UserProfile`

user তৈরি হলে signal-এ নিজে তৈরি হয় (backup থেকে load-এ নয়)।

| ঘর | অর্থ |
|---|---|
| `theme_mode` | light / dark |
| `accent`, `background` | রং |
| `language` | en / bn |
| `view_mode` | auto (home screen থেকে খুললে app view) / app / web |
| `phone` | |
| `money_reminders` | সকালের টাকার ইমেইল |
| `card_alerts`, `card_alerts_sent` | কার্ড সতর্কতা ([ডক](../04-cards/alerts-dates-waiver.md)) |
| `card_plan` | কার্ড pay plan-এর নিজের টাকা, আর কোন আয়ের উত্তর দেওয়া হয়েছে (`income`) |
| `card_summary_email` | কার্ডের মাসিক সারাংশ ইমেইলে (দৈনিক সতর্কতা থেকে আলাদা সুইচ) ([ডক](../04-cards/split-repeat-summary.md)) |
| `card_not_repeats` | "Not monthly" বলা সাবস্ক্রিপশনের প্রস্তাব (`"<card id>:<নোটের শব্দ>"`) |
| `app_shortcuts` | app icon-এর shortcut |
| `page_bars` | কার্ড, পাওনাদার, দেনাদার, দোকান, খামার ও Productivity-র উপরের বারে নিজের বাছা পাতা ([ডক](../07-platform/page-bar.md)) |

ফোন app view-র layout: `templates/partials/app_shell.html`; মেনু `nav_sections.html` (sidebar ও "More" sheet দুটোতেই দেখায়)।

## Account পাতা (`account/`)

profile, ইমেইল (password নিশ্চিত করে), password বদল, two-step, device তালিকা, এবং admin-দের security settings।

## User admin (`users/`) — কেবল superuser

- তালিকা, যোগ, edit, dashboard access।
- নতুন user: password দিন, অথবা ইমেইলে password বাছার link।
- **শেষ admin**-এর admin অধিকার সরানো যায় না।

## Dashboard access

কোন user কোন অংশ (personal / business / productivity) দেখবেন — [core access](../05-business/00-core-access-and-conventions.md)।
