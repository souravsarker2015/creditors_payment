# ফোনের অন্য অ্যাপ থেকে Share

বানানো হয়েছে ২৫ ডিসেম্বর ২০২৬। কোড: [share.py](../../apps/core/share.py), manifest [pwa.py](../../apps/core/pwa.py)-তে।

ফোনে install করা FinTrack-এ যেকোনো অ্যাপ থেকে Share করা যায়। POST `/core/share/` (`share_in`):

| যা শেয়ার হলো | যা হয় |
|---|---|
| ব্যাংকের স্টেটমেন্ট PDF | কোন কার্ড আর পাসওয়ার্ড জিজ্ঞেস করে, তারপর [PDF পড়া](../04-cards/statement-pdf.md) |
| কার্ড নিয়ে ব্যাংকের SMS | সোজা [SMS পড়ার পাতা](../04-cards/record-from-sms.md) |
| ব্যাংকের কার্ড-অফারের মেসেজ | একই পথে, তবে ভরা [অফারের ফর্মে](../04-cards/best-card-and-offers.md) |
| অন্য লেখা বা লিংক | Productivity থাকলে task, note বা পড়ার তালিকা; না থাকলে কী কী নেওয়া যায় তা বলে |

## কেন এভাবে

- **POST, GET নয়:** GET-এ SMS-এর লেখা ঠিকানায় বসত, আর ফোনের history ও সার্ভারের log-এ থেকে যেত।
- **CSRF নেই (`csrf_exempt`), তাই কিছুই সেভ হয় না।** Android নিজে form পাঠায়, token থাকে না। এই view শুধু পাতা দেখায়; সেভ হয় অ্যাপের নিজের form থেকে, স্বাভাবিক token সহ। **এখানে কখনো কিছু সেভ করবেন না।**
- PDF সার্ভারে রাখা হয় না: base64 হয়ে পাতার ভেতরেই ফোনে ফেরে, সেখান থেকে পাঠানো হয়। ৫ MB পর্যন্ত।

## মনে রাখুন

- আগে install করা অ্যাপ পুরোনো manifest দিয়ে GET `work:share` ডাকতে পারে; সেটা রাখা আছে। PDF শেয়ার পেতে অ্যাপ একবার খুলে কিছুক্ষণ পরে দেখুন, না এলে আবার install।
- iPhone-এর Safari share target মানে না।

## Test

[test_share.py](../../apps/core/tests/test_share.py)
