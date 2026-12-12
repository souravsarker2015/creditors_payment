# উপরের বারের ক্যালেন্ডার

Calculator-এর পাশের ছোট ক্যালেন্ডার বোতাম (আইকনে আজকের তারিখ লেখা), বা যেকোনো পাতায় **Alt+K**। ফোনের app view-তে "More" sheet-এও আছে। পুরোটাই browser-এ চলে: কিছু সংরক্ষণ বা server-এ পাঠানো হয় না, কোনো URL বা model নেই, backup-এ কিছু যোগ হয়নি।

## ফাইল

- [nav_calendar.html](../../templates/partials/nav_calendar.html) — panel-এর markup ও লেখা (`window.FTNavCal`: ভাষা, বাংলা মাসের নাম, ছুটি, অনুবাদ)। [base.html](../../templates/base.html) সাইন-ইন করা পাতায় calculator-এর পরে include করে।
- [navcal.js](../../static/js/navcal.js) — Alpine component `navCal`, Alt+K, বোতামের তারিখ (প্রতি মিনিটে ও tab-এ ফিরলে ঠিক করে), এবং `window.FTBangla`।
- CSS: [app.css](../../static/css/app.css)-এর শেষে `.ncal*`।

## কী দেখায়

- **একটা দিন** (খুললে আজ): "আজ / আগামীকাল / ৪৫ দিন পরে / ৩ দিন আগে" (১৪ দিনের বেশি হলে সপ্তাহ, ৬০-এর বেশি হলে মাস+দিন), পুরো তারিখ, বাংলা তারিখ, হিজরি তারিখ, ছুটির নাম, শুক্র/শনি হলে "সাপ্তাহিক ছুটি"।
- **মাসের ঘর**: flatpickr inline (আগে থেকেই প্রতিটা পাতায় লোড করা, theme করা)। প্রতিটা দিনের নিচে ছোট করে বাংলা তারিখ (বাংলা মাসের ১ তারিখে মাসের নাম); "বাংলা তারিখ" chip দিয়ে বন্ধ করা যায় (`localStorage` `ft-ncal-bn`)। ছুটিতে লাল বিন্দু, শুক্র-শনি হালকা রঙে।
- **দিন গুনুন**: প্রথম ও শেষ দিনে ট্যাপ → কত দিন, সপ্তাহ বা মাস+দিন, এবং "দুই দিনসহ গুনলে"।
- **N দিন পরে / আগে**: বাছাই করা দিন থেকে (৭, ১৫, ৩০, ৪৫, ৯০ chip), ফলাফলে ট্যাপ করলে সেই দিনে যায়।

## নিয়ম ও সতর্কতা

- **বাংলা তারিখ**: `FTBangla.toBangla` — [bangla.py](../../apps/business/calendar/bangla.py)-র একই ২০১৯ নিয়ম। খামারের ক্যালেন্ডারের [calendar.js](../../static/js/calendar.js) এটাই ব্যবহার করে; নিয়ম বদলালে Python ও এই JS দুটোই বদলান।
- **হিজরি**: browser-এর `Intl` (`islamic-umalqura`) থেকে এক দিন পিছিয়ে, কারণ বাংলাদেশে চাঁদ সাধারণত এক দিন পরে দেখা যায়। চাঁদ দেখার উপর নির্ভর করে বলে "≈" চিহ্ন ও tooltip আছে। বাংলায় Intl যে "যুগ" শব্দ জোড়ে, সেটা বাদ দিতে `formatToParts` থেকে দিন-মাস-বছর জোড়া হয়।
- **ছুটি**: শুধু নির্দিষ্ট তারিখেরগুলো — [services.py](../../apps/business/calendar/services.py)-র `NATIONAL_DAYS` ও `BANGLA_FESTIVALS`-এর হুবহু কপি nav_calendar.html-এ। একটা বদলালে অন্যটাও বদলান। ঈদ ইত্যাদি চাঁদের উপর নির্ভর করে, তাই নেই।
- **Panel**: `<dialog popover>` — top layer-এ থাকে, তাই পাতার কোনো কিছু এর উপরে আসতে পারে না; Esc বা বাইরে ট্যাপে বন্ধ। কম্পিউটারে যে বোতাম থেকে খোলা তার ঠিক নিচে (`place()`, পর্দার ভেতরে রেখে); ফোনে (`< 640px`) নিচ থেকে sheet। পুরনো browser-এ popover না থাকলে শুধু তখনই `@oddbird/popover-polyfill` লোড হয়।
- flatpickr instance Alpine-এর data-তে রাখা যাবে না (proxy হলে ভাঙে) — closure-এর `fp`-এ থাকে।
- সাইন-আউট পাতায় নেই।

## টেস্ট

[test_nav_calendar.py](../../apps/core/tests/test_nav_calendar.py) — বোতাম calculator-এর পরে, dialog, script, আইকনে আজকের তারিখ, বাংলা লেখা।
