# Authentication ও নিরাপত্তা

## Login

- [backends.py](../../apps/accounts/backends.py): username (হুবহু), অথবা ইমেইল — যখন ঠিক **একটি** অ্যাকাউন্টে সেই ইমেইল।
- ব্যবহারকারী না পেলেও সমান সময় ব্যয় করে (অ্যাকাউন্ট আছে কিনা ধরা না যায়)।
- session ৩০ দিন।
- `/admin/login/` অ্যাপের login-এ পাঠায়, যাতে two-step এড়ানো না যায়।

## সীমা (cache-ভিত্তিক, [forms.py](../../apps/accounts/forms.py))

প্রতিটি সংখ্যা admin বদলাতে পারেন (`/accounts/account/email-and-jobs/#limits`) — পুরো বিবরণ [অপব্যবহার ঠেকানোর সীমা](../07-platform/rate-limits.md)-য়। শুরুর মান:

| কী | সীমা | সময় |
|---|---|---|
| একই নাম + একই জায়গা থেকে ভুল password | ৫ (`limit_login_pair`) | ১৫ মিনিট (`limit_login_minutes`) |
| একই অ্যাকাউন্টে মোট | ২০ (`limit_login_account`) | ঐ |
| একই জায়গা থেকে মোট | ৫০ (`limit_login_place`) | ঐ |
| এক জায়গা থেকে নতুন অ্যাকাউন্ট | ৫ (`limit_signup`) | ঘণ্টায় |
| এক ঠিকানায় reset ইমেইল | ৩ (`limit_reset`) | ঘণ্টায় |
| এক জায়গা থেকে reset-এর অনুরোধ | ১০ (`limit_reset_place`) | ঘণ্টায় |

reset পাতা ইমেইল থাকুক বা না থাকুক একই দেখায়। reset link ২৪ ঘণ্টা।

## Signup

`SecuritySettings.open_signup` বন্ধ থাকলে নিজে অ্যাকাউন্ট খোলা যায় না। ইমেইল অনন্য।

## Two-step sign-in ([totp.py](../../apps/accounts/totp.py), [twofactor.py](../../apps/accounts/twofactor.py))

- TOTP (RFC 6238): ৬ সংখ্যা, ৩০ সেকেন্ড, ±১ ধাপ; ব্যবহৃত কোড আবার চলে না।
- password ঠিক হলে কোড দিতে ১০ মিনিট; admin-এর সংখ্যা (`limit_two_step`, শুরুতে ৫) বার ভুল হলে আবার password থেকে। এমন ৩ রাউন্ড (`twofactor.ROUNDS`) হলে অ্যাকাউন্টের সাইন ইন `limit_login_minutes` বন্ধ।
- বিশ্বস্ত device ৩০ দিন।
- ১০টি recovery code (hash রাখা হয়)।
- policy: `optional` / `admins` / `everyone` — বাধ্যতামূলক হলে [TwoFactorPolicyMiddleware](../../apps/accounts/middleware.py) setup পাতায় পাঠায় এবং বন্ধ করা যায় না।

## "কোথায় sign in আছেন" ([signins.py](../../apps/accounts/signins.py))

- প্রতি login-এ `SignIn` (device cookie ২ বছর, IP, user agent)।
- অচেনা device-এ প্রথমবার হলে মালিককে ইমেইল।
- আলাদা বা সব অন্য device sign out।
- শেষ হওয়া ইতিহাস ৯০ দিন; "last active" ৫ মিনিট অন্তর।

## গোপন তথ্য

`TwoFactor` ও `SignIn` ব্যক্তিগত backup ("My data")-এ যায় না। পুরো সিস্টেমের backup-এ `TwoFactor` ও `SignIn` app-এর টেবিল হিসেবে থাকে — backup ফাইল গোপন রাখুন।
