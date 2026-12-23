# উপরের বারের Calculator

উপরের বারের Calculator বোতাম, যেকোনো পাতায় **Alt+C**, বা ফোনের "More" sheet। ডেস্কটপে ভাসমান panel: টেনে সরানো যায়, পেছনের ফর্ম ব্যবহার করা যায়। ফোনে নিচ থেকে ওঠা sheet। সব হিসাব browser-এ হয়: কোনো URL, model বা backup-এর অংশ নেই। শুধু history (৭ দিন, শেষ ৩০টি) এই browser-এ থাকে, logout-এ মুছে যায়।

## ফাইল

- [calculator.html](../../templates/partials/calculator.html) — markup, আর সব লেখা `window.FTCalcConfig.i18n`-এ (বাংলা অনুবাদ এখানে থেকেই যায়)।
- [calculator.js](../../static/js/calculator.js) — expression engine (`eval()` নেই), Alpine component `calculator`, টুলের হিসাব।
- CSS: `static/css/app.css`-এর `.calc-*`।

## Calculate ট্যাব

- **Basic / Scientific** toggle (মনে থাকে: `ft-calc-sci`)। Scientific-এ বাড়তি ১৫টি বোতাম:
  - `2nd` চাপলে: sin → sin⁻¹, cos → cos⁻¹, tan → tan⁻¹, ln → eˣ, log → 10ˣ, √ → ∛, x² → x³ (একবার চাপার পর আবার আগের মতো)।
  - `Deg`/`Rad` — কোণ ডিগ্রিতে না রেডিয়ানে (মনে থাকে: `ft-calc-deg`; default ডিগ্রি)।
  - `1/x` (পুরো লেখাকে `1 ÷ (…)` করে), `n!`, `π`, `e`, `Ans` (শেষ "="-এর উত্তর)।
- টাইপও করা যায়: `sin 30`, `√2`, `2^10`, `5!`, `2π`, `log 1000`, `3(4)`। বাংলা অঙ্ক (০–৯) চলে।
- **নিয়ম:** পাশাপাশি লিখলে গুণ (`2π`, `2 sin 30`); `^` ডান থেকে (`2^3^2 = 512`); `−2^2 = −4` (কাগজের মতো)। শতাংশ আগের মতো ব্যবসার নিয়মে: `500 + 15% = 575`, `2000 × 5% = 100`।
- ভুল হলে: শূন্য দিয়ে ভাগ → "Can't divide by zero"; `√−1`, `ln 0`, `tan 90°`, `171!`, `asin 2` → "Not a number for that"; বাকি → "Check the expression"।
- খুব বড় বা খুব ছোট উত্তর `×10^` আকারে দেখায়।

## Tools ট্যাব (দলে দলে)

| দল | টুল | কী বলে |
|---|---|---|
| Loans | **Loan EMI** | মাসিক কিস্তি (কমতে থাকা বাকির ওপর সুদ), মোট সুদ, মোট শোধ; প্রসেসিং ফি দিলে হাতে কত পাবেন আর আসল বার্ষিক রেট। "How much can I borrow?" — মাসে কত দিতে পারেন থেকে কত ঋণ। মেয়াদের chip (৬ মাস–১০ বছর)। "Year by year / Month by month" টেবিল: কত শোধ হলো, সুদ, কত বাকি। |
| | **Pay a loan off early** | বাকি, রেট, বাকি মাস + প্রতি মাসে বাড়তি বা এখন এককালীন → কত সুদ বাঁচে, কত আগে শেষ। |
| | **Flat rate → real rate** | এনজিও/দোকানের ফ্ল্যাট রেটের আসল (কমতে থাকা বাকির) বার্ষিক রেট — একই কিস্তি দেয় এমন রেট খুঁজে (bisection)। |
| | Simple interest | আগের মতো। |
| Savings & deposits | **Fixed deposit (FDR)** | "Grows to the end": প্রতি ৩ মাসে মুনাফা যোগ, মুনাফা থেকে কর (default ১০%, TIN না থাকলে সাধারণত ১৫%), চার্জ (আবগারি শুল্ক ইত্যাদি) বাদে মেয়াদ শেষে কত। "Paid monthly" / "Every 3 months": সঞ্চয়পত্র বা মাসিক মুনাফার আমানত — প্রতি কিস্তিতে কর বাদে কত। |
| | Savings (DPS) | আগের মতো। |
| | **Save for a goal** | লক্ষ্য, কত বছরে, মুনাফার হার, আগে জমানো → প্রতি মাসে কত রাখতে হবে। |
| Credit cards | **Card: only the minimum** | বাকি, সুদ, ন্যূনতম % ও কমপক্ষে ৳ → শুধু ন্যূনতম দিলে কত দিনে শোধ আর মোট সুদ (কখনো শোধ না হলে তাও বলে); নিজের একটা অঙ্ক দিলে কত দিনে আর কত সুদ বাঁচে। |
| | **Card: cash withdrawal** | তোলা টাকা, ফি %, ফির ওপর ভ্যাট (default ১৫%), সুদ, কত দিন পর শোধ → মোট খরচ আর বার্ষিক হারে কত। |
| Money | Discount, VAT, Profit & margin, Split bill | আগের মতো। |
| Bazar & farm | Rate × quantity, Unit converter, Cash count, Amount in words | আগের মতো। |

- ঋণ, ফ্ল্যাট রেট, কার্ডের ন্যূনতম, FDR, DPS ও লক্ষ্যে ফলের নিচে একটি **ভাগের বার**: আসল বনাম সুদ (লাল) বা আপনার টাকা বনাম মুনাফা (সবুজ), শতাংশসহ।
- প্রতিটি টাকার ফলের পাশে "Continue in the calculator" আর (কোনো ফর্মের টাকার ঘর বাছা থাকলে) "Put into the form field"। "Save to history" প্রধান টাকার অঙ্কটি রাখে (লেখা-ফল যেমন "6 years 9 months" হলে পরের টাকার অঙ্কটি)।
- হিসাবের helper (`emiOf`, `payOff`, `rateFor`) `window.FTCalc`-এ খোলা — browser console-এ যাচাই করা যায়।

## সতর্কতা

- সব হিসাব আনুমানিক: ব্যাংক দিন গুনে সুদ ধরে, কর/চার্জের নিয়ম বদলায়। টুলের নিচের ছোট লেখায় তা বলা আছে।
- নতুন টুল যোগ করলে: `t`-এ ঘর, `rows`-এ `case`, `toolNames`-এ নাম (নইলে মনে রাখা টুল খোলে না), template-এ tile আর panel, আর বাংলা।

## টেস্ট

[test_core.py](../../apps/core/tests/test_core.py) — calculator প্রতিটি সাইন-ইন করা পাতায় আসে, script-এর version। হিসাবগুলো Playwright দিয়ে দেখা হয়েছে (২৪ ডিসেম্বর ২০২৬): `2sin(30)+√16+5! = 125`, ৳৫ লাখ ১২% ৩৬ মাসে কিস্তি ৳১৬,৬০৭.১৫, ফ্ল্যাট ১২% এক বছরে আসল রেট ২১.৪৬%।
