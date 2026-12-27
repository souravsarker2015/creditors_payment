# একজন merchant-এর কাছে সর্বোচ্চ কত টাকা

২৭ ডিসেম্বর ২০২৬-এ বানানো। কোড: [risk.py](../../apps/cards/risk.py), `claim_views.limit_view` (`cards/merchants/<id>/limit/`, POST), [_hold_limit.html](../../apps/cards/templates/cards/_hold_limit.html), [_plan_risk.html](../../apps/cards/templates/cards/_plan_risk.html)।

সব টাকা একজনের কাছে থাকলে তিনি আটকে দিলে সবটাই আটকে যায়। তাই প্রত্যেকের জন্য একটা সীমা।

**এটা শুধু সতর্ক করা।** plan বদলায় না, কোনো রেকর্ড আটকায় না। (কার্ডের নিজের limit আলাদা জিনিস, সেটা কখনো পার হয় না।)

## সীমা কোথা থেকে

1. `Merchant.hold_most`: নিজের দেওয়া। `0` = সীমা নেই।
2. ফাঁকা হলে admin-এর সাধারণটা: `ServerSettings.hold_most` (শুরুতে `0`, মানে সীমা নেই)।

`ServerSettings.hold_near` (৮০%): সীমার এতটুকু হলে হলুদ।

## কী দেখায়

| জিনিস | মানে |
|---|---|
| `Level` (`level`, `levels`) | এখন তাঁর কাছে যত (`MerchantRow.owed`) বনাম সীমা: merchant-এর তালিকা, তাঁর পাতা, পেমেন্ট সেভের পরে |
| `spans`, `with_them`, `peak` | plan ধরে কোন দিন তাঁর কাছে কত থাকবে। এখনকার টাকা যে বিলে যাবে সেই দিন পর্যন্ত; নতুন ধাপের টাকা (cut বাদে) সেই বিলের শেষ তারিখ পর্যন্ত; কোনো বিলে না লাগা টাকা থেকেই যায় |
| `Step` (`step`) | plan-এর কোনো ধাপে সীমা পার হলে: কত হবে, আর সময়মতো পারবেন ও জায়গা আছে এমন সবচেয়ে সস্তা অন্যজন, এক চাপে বদল (`action=via`) |
| সতর্কতা | `alerts.risk_steps`, `hold:<id>:<বছর>-<সপ্তাহ>`: সীমা পার থাকলে সপ্তাহে একবার |

রেকর্ডের ফর্মে টাকা লেখার সময়ই জানায় সীমা পার হবে কি না।

## টেস্ট

[test_risk.py](../../apps/cards/tests/test_risk.py)
