# মাসের নিরাপত্তার সারসংক্ষেপ (ইমেইল)

মাসে একবার ছোট ইমেইল: কতবার সাইন ইন, কয়টি নতুন ডিভাইস, কয়টি ভুল চেষ্টা, ডেটার কয়টি কপি, কী বদলেছে। সব ঠিক থাকলে এক লাইনে বলে "All quiet"।

কোড: [safety_mail.py](../../apps/accounts/safety_mail.py), সংখ্যাগুলো [history.py](../../apps/accounts/history.py)-র `Month`, template `accounts/email/safety_month.*`। টেস্ট: `apps/accounts/tests/test_safety_mail.py`।

## নিয়ম

- যায় পরের মাসের ২ তারিখে, `remind_hour`-এর পরে। worker বন্ধ থাকলে ৮ তারিখ পর্যন্ত চেষ্টা চলে (`FROM`, `UNTIL`)। ১ তারিখে নয়, কারণ সেদিন টাকার ইমেইল যায়।
- প্রত্যেকে মাসে একটি (`UserProfile.safety_email_sent`)। ব্যর্থ হলে পরের ঘণ্টায় আবার।
- যে মাসে অ্যাকাউন্টে কিছুই হয়নি, সে মাসে ইমেইল যায় না।
- "Was this you?"-তে যে ডিভাইস চেনা বলা হয়েছে, তার পাশে সেটা লেখা থাকে।
- [নিরাপত্তার যাচাইয়ে](two-step-sign-in.md) কিছু বাকি থাকলে শুধু প্রথমটি বলে।
- ইমেইলে টাকার অঙ্ক নেই, নিজে থেকে কিছু করে এমন লিংকও নেই।

## বন্ধ করা

- নিজে: Notifications পাতার "Choose what you get" (`UserProfile.safety_email`)।
- সবার জন্য admin: `ServerSettings.safety_email_on`।

পাতায় একই সংখ্যা: [নিরাপত্তার ইতিহাস](security-history.md)-এর উপরে, `?month=2026-12`।
