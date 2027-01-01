# সমিতি ("Samity")

১ জানুয়ারি ২০২৭-এ বানানো। সমিতি, কমিটি বা লটারিতে প্রতিবার কত জমা দেন, কার পালা, আর আপনার পালা কবে।

কোড: [goals/samity.py](../../apps/goals/samity.py), model [goals/models.py](../../apps/goals/models.py), template `goals/samity_list.html`, `samity_detail.html`, `samity_form.html`, `plain_form.html`। CSS `smt-*`।

## ডেটা

- **Samity:** `user`, `name`, `kind`, `amount` (এক ভাগে প্রতিবার), `shares` (আপনার কয় ভাগ), `frequency` (`WEEKLY`/`BIWEEKLY`/`MONTHLY`), `start_date`, `members` (মোট কতবার), `holder`, `phone`, `note`, `is_active`।
- **SamityTurn:** `samity`, `number`, `name`, `mine`। শুধু যে পালার কথা জানা আছে সেগুলোই থাকে।
- **SamityEntry:** `samity`, `transaction_type` (`PAY` জমা / `GET` পাওয়া), `amount`, `turn`, `more` (বাকিটা এখনো আসেনি), `wallet`, `receipt`, `date`, `note`।

| `kind` | কীভাবে চলে |
|---|---|
| `turns` | N ভাগ, N বার। প্রতিবার সবাই দেন, একজন পুরো টাকা নেন (পালা বা লটারি) |
| `end` | একজনের কাছে জমা থাকে, শেষে সব ফেরত, অনেক সময় লাভসহ |

## হিসাব (`State`)

- **এটা আয় বা খরচ নয়।** `State.held`: শূন্যের বেশি হলে আপনার টাকা তাঁদের কাছে; কম হলে আপনার পালা হয়ে গেছে, আর ওই পরিমাণ জমা দেওয়া বাকি (`owe`)।
- পালা নেওয়া শেষ হলে (`more` বন্ধ) পুরো pot ধরা হয়, তাই যিনি চালান তিনি কিছু কেটে রাখলেও শেষে হিসাব শূন্যে আসে।
- `behind`/`missed`: আজ পর্যন্ত যত কিস্তির দিন গেছে তার তুলনায় কত কম দেওয়া হয়েছে। দেরি হলে পাতায় প্রথম কোন দিন থেকে দেরি তা লেখা থাকে।
- `all_states(user)` এক পাতায় একবারই পড়ে (`core/once`), তাই ফেরত আসা `State` বদলাবেন না। `balances_on(user, day)`: কোনো এক দিনের শেষে যা ছিল।
- `is_active=False` মানে সরিয়ে রাখা: মনে করানো নেই, মোট হিসাবেও নেই।

## পাতা

`/goals/samity/` (`samity_list`), `new/`, `<pk>/` (`samity_detail`), `<pk>/edit/`, `<pk>/turns/` (নাম লেখা, শুধু POST), `<pk>/toggle-active/`, `<pk>/delete/`, `entries/<pk>/edit|delete/`।

- যোগ করার ফর্মে সামনে শুধু দরকারি ঘর; "আগেই শুরু হয়েছে" আর "দুই ভাগ, টাকা কার কাছে, নোট" ভাঁজ করা (`SamityForm.front`, `folds`)। আগে থেকে জমা থাকলে (`before`) সেটা ওয়ালেট ছাড়া একটা `PAY` হয়।
- টাকা পাওয়া শুরু হলে `kind` আর বদলানো যায় না।

## আপনি চালালে ("If you run it")

১ জানুয়ারি ২০২৭-এ যোগ। কোড: [goals/samity_run.py](../../apps/goals/samity_run.py), template `goals/samity_members.html`, `_samity_board.html`, `samity_members_edit.html`, CSS `smr-*`।

- `Samity.runs` চালু করে, `Samity.run_from`: কত নম্বর জমা থেকে হিসাব রাখা শুরু (তার আগেরগুলো নিয়ে কাউকে কিছু বলা হয় না)।
- **SamityMember:** `samity`, `name`, `phone`, `shares`। **SamityPaid:** `member`, `number`, `date`; এক সদস্যের এক জমায় একটাই।
- `/goals/samity/<pk>/members/` (`samity_members`, `?time=<নম্বর>`): কে দিয়েছে টিক, যারা দেয়নি তাদের জন্য মেসেজ (kind `samity`), পুরো গ্রুপের লেখা। টিক htmx দিয়ে পাতার অংশটুকুই বদলায়। আপনার নিজের অংশ নিজের জমা লিখলে নিজে থেকেই টিক হয়।
- `members/edit/` (`samity_members_edit`): নাম, ফোন, শেয়ার। `members/stop/` (`samity_run_stop`): আর চালান না; তালিকা থেকে যায়।
- **বাকিদের টাকা আপনার নয়**, তাই ওয়ালেট, মোট বা রিপোর্ট কোথাও ধরা হয় না।
- Bell `samity-run:`: জমার দিনের `ServerSettings.samity_run_days` দিন পরে (১; ০ = কখনো না) কে কে দেয়নি। [এই সপ্তাহ](this-week.md) পাতাতেও আসে।
- Migration `goals/0006`। টেস্ট: [test_samity_run.py](../../apps/goals/tests/test_samity_run.py)

## কোথায় কোথায় ধরা হয়

Home (পাওনা, দেনা, Attention, সম্প্রতি লেখা), [সামনের টাকার হিসাব](upcoming-report-reminders.md) (কিস্তি আর পালার টাকা, bell-ও এখান থেকে), [এই সপ্তাহ](this-week.md), [আয় ছাড়া মাস](no-income.md), [আপনার বছর](your-year.md), Money report-এর "Loans and savings", মাসের ইমেইল, [যাকাত](zakat.md), [ওয়ালেট](wallets.md), [ভরসার মানুষের পাতা ও পরিবারের কাগজ](../02-accounts/trusted-person.md), search।

Backup, My data আর CSV-তে আছে। migration: `goals/0005_samity_big_costs`।

## টেস্ট

[test_samity.py](../../apps/goals/tests/test_samity.py)
