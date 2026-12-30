# merchant কবে, কয়টায় টাকা ফেরত দেবেন

২৬ ডিসেম্বর ২০২৬-এ বানানো। কোড: [promise.py](../../apps/cards/promise.py), `views.promise_view` (`cards/merchants/<id>/time/`, শুধু POST), [_promise_form.html](../../apps/cards/templates/cards/_promise_form.html), [_promises.html](../../apps/cards/templates/cards/_promises.html), ইমেইল `cards/email/promise*.html|txt`।

## কেন

কার্ডে merchant-কে টাকা দেওয়ার সময় তিনি বলেন "কাল বিকেল ৫টায় দেব"। সেই কথাটা লেখা থাকে। সময় পেরিয়ে গেলেও টাকা না এলে merchant ইমেইল পান, আপনি সতর্কতা আর ইমেইল পান।

## ডেটা (`CardEntry`, migration `0042_merchant_promise`)

| ঘর | মানে |
|---|---|
| `date` + `taken_at` | কোন দিন, কয়টায় টাকাটা নিলেন (সময় ঐচ্ছিক) |
| `back_at` | কোন দিন, কয়টায় ফেরত দেবেন। ফাঁকা = কিছু বলেননি |
| `back_look` | পরের বার কখন দেখতে হবে (ভেতরের হিসাব; index আছে) |
| `back_told` | কতবার জানানো হয়েছে |
| `back_soon` | সময়ের আগে একবার মনে করানো বাকি (migration `0043`) |
| `back_missed` | কতবার সময় দিয়ে রাখেননি, তারপর নতুন সময় দিয়েছেন ([merchant-report-card.md](merchant-report-card.md)) |

শুধু দিন দিলে সময় ধরা হয় admin-এর `promise_hour` (১৮টা)। নতুন সময় দিলে (`stamp`, `set_time`) মনে করানো আবার শুরু থেকে গোনা হয়। backup-এ সব ঘর যায়।

## কোথায় লেখা যায়

- কার্ডে merchant-কে দেওয়ার ফর্মে: "Tomorrow", "In 2 days", "In a week", বা দিন ও সময় নিজে বেছে। বিলের শেষ দিন পার হলে তখনই সতর্ক করে।
- merchant-এর পাতায় প্রতিটি খোলা পেমেন্টে "Set when they'll give it back" (`#reminders`)।
- "টাকা দিয়েছেন?" প্রশ্নে "They gave a time" ([merchant-money-question.md](merchant-money-question.md))।

মানা হয় না (`problem`): টাকা দেওয়ার আগের সময়, পেরিয়ে যাওয়া সময়, এক বছরের বেশি দূরের সময়।

Dashboard, pay plan, "Card step today" আর merchant-এর পাতায় "Money coming back to you" তালিকা দেখায় কে, কত, কবে, কোন বিলের জন্য, আর না এলে কী হবে।

## সময়ের আগে (`run_soon`, `soon_message`)

বলা সময়ের `promise_before` (৩) ঘণ্টা আগে merchant একবার ভদ্র একটা ইমেইল পান (SMS/WhatsApp চালু থাকলে সেটাও, `merchant_text.send_soon`)। আপনি কিছু পান না। সময়টা যদি এই ৩ ঘণ্টার ভেতরেই ঠিক করা হয়, তাহলে যায় না (`_too_near`)। নতুন সময় দিলে তার আগে আবার একবার। টাকা এসে গেলে যায় না।

## সময় হলে (`run_all`, `run`, `tell`)

1. `back_look` + `promise_wait` মিনিট পেরোলে `services.merchant_open` দিয়ে দেখা হয় টাকাটা এখনো তাঁর কাছে কি না। ফেরত লেখা থাকলে, বা তিনি বিল দিয়ে থাকলে, **কিছুই যায় না**।
2. বাকি থাকলে:
   - **merchant:** ইমেইল (বাংলা, নিচে ইংরেজি, সাথে তাঁর statement PDF)। শর্ত `merchant_mail.can_email`: ইমেইল ঠিকানা আছে আর তাঁকে মনে করানো চালু। SMS/WhatsApp তাঁর জন্য চালু থাকলে সেটাও (`merchant_text.send_promise`)।
   - **আপনি:** bell-এ জরুরি সতর্কতা (ফোনেও, [phone-push](../07-platform/phone-push.md) চালু থাকলে), আর ইমেইল। ইমেইলে লেখা থাকে merchant-কে জানানো গেছে কি না, আর "Got it back" ও "নতুন সময়" বোতাম। প্রোফাইলে কার্ডের ইমেইল বন্ধ থাকলে আলাদা ইমেইল যায় না, merchant-এর ইমেইলের Bcc যায়।
3. তারপরও না এলে প্রতি `promise_again` ঘণ্টায় আবার, মোট `promise_most` বার।

একই merchant-এর কয়েকটি পেমেন্ট একসাথে দেরি হলে একটাই ইমেইল।

merchant নিজের পেজে "টাকা দিয়েছি" বা "আরও সময় লাগবে" বলে থাকলে, আপনার উত্তর না আসা পর্যন্ত কিছু যায় না ([merchant-own-page.md](merchant-own-page.md))।

### নিরাপত্তা

- দুই worker বা পাতা একসাথে দেখলেও একবারই যায়: `back_look` মিলিয়ে `update()` করে যে আগে নেয় সে পাঠায়।
- একটা ইমেইলও না গেলে গোনা হয় না, ১৫ মিনিট পরে আবার (`RETRY`)।
- সময়টা ৭ দিনের বেশি আগে পেরিয়ে থাকলে (`STALE`; সার্ভার বন্ধ ছিল, পুরোনো backup ফেরানো) merchant-কে নয়, শুধু আপনাকে জানানো হয়।
- ফেরত লেখা থাকলেও ৩০ দিন (`LOOK_BACK`) দিনে একবার দেখা হয়, যদি সেই রেকর্ড মুছে ফেলা হয়।

## কে চালায়

worker প্রতি মিনিটে ("merchant promises")। worker না থাকলে `PromiseMiddleware`: যেকোনো পাতা খুললে, মিনিটে বড়জোর একবার। চুপ থাকার সময়ে শুধু **প্রথম** খবরটা যায় (সময়টা আপনারই দেওয়া), `quiet_promise` বন্ধ করলে সেটাও সকালে।

## Admin (`/accounts/account/email-and-jobs/#promise`)

`promise_before` (৩ ঘণ্টা; ০ = আগে কিছু যায় না), `claim_link` (চালু), `promise_hour` (১৮), `promise_wait` (০ মিনিট), `promise_again` (২৪ ঘণ্টা; ০ = একবারই), `promise_most` (৩; ০ = কিছুই যায় না), `quiet_promise` (চালু)।

## অন্য জায়গায় প্রভাব

- **Pay plan:** টাকাটা ওই দিনের আগে গোনা হয় না ([merchant-turnaround.md](merchant-turnaround.md))।
- **"টাকা দিয়েছেন?" প্রশ্ন:** বলা সময়ের আগে করা হয় না, যদি না সময়টা বিলের শেষ দিনের পরে পড়ে। promise-এর সতর্কতা গেলে `back:` সতর্কতা আর যায় না, তাই একই কথা দুবার আসে না।
- "They keep it for the bill" বাছলে বলা সময় মুছে যায়।
- AI-ও জানে কবে ফেরত দেওয়ার কথা।

## টেস্ট

[test_promise.py](../../apps/cards/tests/test_promise.py), সময়ের আগের কথা: [test_claims.py](../../apps/cards/tests/test_claims.py) (`SoonTests`)

## এক লাইনে একসাথে (৩০ ডিসেম্বর ২০২৬)

মার্চেন্টের পাতার "What they hold, and by when"-এ একই দিন, একই কার্ড ও একই ফেরতের সময়ের পেমেন্টগুলো এক লাইনে (`views._Held`), নিচে আলাদা পরিমাণগুলো।
সেখানে "Set when they'll give it back" সবগুলোর জন্য একবারেই সময় বসায় (`promise_view` অনেক `entry` নেয়)।
