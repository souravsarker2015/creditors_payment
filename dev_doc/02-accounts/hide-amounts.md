# টাকার অঙ্ক লুকানো (Hide amounts)

পাশে কেউ থাকলে চোখের আইকনে এক চাপে সব পাতায় ৳1,25,000-এর জায়গায় ৳••• দেখায়। আবার চাপলে আগের মতো।

কোড: [amounts.js](../../static/js/amounts.js), বোতামের চেহারা `app.css`-এ। টেস্ট: `apps/accounts/tests/test_hide_amounts.py`।

## কোথায় বোতাম

- Home-এর বড় সংখ্যার পাশে, উপরের bar-এ (৪৮০px বা বেশি চওড়ায়), account মেনুতে, ফোনের More sheet-এ, আর কম্পিউটারে `Alt+M`।
- নতুন বোতাম বসাতে `data-amt-toggle` দিলেই চলে।

## নিয়ম

- **শুধু পর্দার লেখা বদলায়,** আসল তথ্য নয়। input-এর সংখ্যা, calculator আর server-এ যা যায় তা আগের মতো থাকে।
- script `<head>`-এ চলে, তাই পাতা খোলার সময় আসল অঙ্ক এক মুহূর্তও দেখা যায় না। htmx-এ পরে আসা লেখাও লুকায় (`MutationObserver`)।
- ধরে `৳` বা `$`-এর পরের সংখ্যা। চিহ্ন ছাড়া লেখা টাকা লুকাবে না, তাই নতুন পাতায় `|money` filter ব্যবহার করুন।
- কোনো জায়গা বাদ দিতে `data-amt-show`।
- chart নিজে `FT.hidden()` দেখে আঁকে, আর বদলালে আবার আঁকে (`<html data-amt-hidden>`)।
- এই ডিভাইসে মনে থাকে (`localStorage["ft-hide"]`)।
- **"Start with amounts hidden"** (`UserProfile.hide_amounts`): প্রতিবার অ্যাপ খুললে, আর কুইক লকের PIN দেওয়ার পরেও, লুকানো অবস্থায় শুরু।

## সীমাবদ্ধতা

ডাউনলোড করা PDF/Excel, ইমেইল ও notification-এ অঙ্ক থাকে। notification-এ কী দেখাবে তা [Notification](../07-platform/notifications.md)-এর সেটিংসে।
