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
| এক অ্যাকাউন্টে ইমেইলে সাইন ইনের কোড | ৫ (`limit_code_mail`) | ঘণ্টায় |
| এক ঠিকানায় reset ইমেইল | ৩ (`limit_reset`) | ঘণ্টায় |
| এক জায়গা থেকে reset-এর অনুরোধ | ১০ (`limit_reset_place`) | ঘণ্টায় |

reset পাতা ইমেইল থাকুক বা না থাকুক একই দেখায়। reset link ২৪ ঘণ্টা।

## Signup

`SecuritySettings.open_signup` বন্ধ থাকলে নিজে অ্যাকাউন্ট খোলা যায় না। ইমেইল অনন্য।

## Two-step sign-in

পাসওয়ার্ডের পরে দ্বিতীয় ধাপ: authenticator app-এর কোড, অথবা ইমেইলে পাঠানো কোড। পুরো বিবরণ [দুই ধাপের সাইন ইন](two-step-sign-in.md)-এ।

## "কোথায় sign in আছেন" ([signins.py](../../apps/accounts/signins.py))

- প্রতি login-এ `SignIn` (device cookie ২ বছর, IP, user agent, আর `how`: শুধু পাসওয়ার্ড / অ্যাপের কোড / ইমেইলের কোড / recovery code / বিশ্বস্ত device / নতুন অ্যাকাউন্ট)। "Recent sign-ins"-এ `how` দেখা যায়।
- অচেনা device-এ প্রথমবার হলে মালিককে ইমেইল, আর আগের device-গুলোতে "Was this you?" ([বিস্তারিত](security-alerts.md))।
- প্রতিটি device-এর শেষ ব্যবহার, "New" (প্রথম ২ দিন, `NEW_FOR`), আর ১৪ দিন অব্যবহৃত থাকলে (`IDLE_DAYS`) মনে করানো। নিজের দেওয়া নাম (`SignIn.name`, `name_device`) পরের সাইন ইনেও থাকে।
- এক চাপে একটি device sign out (জিজ্ঞেস করে না: ভুল হলে আবার সাইন ইন করলেই হয়), বা একসঙ্গে সব অন্য device। তার phone push-ও বন্ধ হয় (`PushDevice.sign_in_device`)।
- শেষ হওয়া সাইন ইনের সারি ৯০ দিন থাকে; পুরো তালিকা [নিরাপত্তার ইতিহাসে](security-history.md)। "last active" ৫ মিনিট অন্তর।

## গোপন তথ্য

`TwoFactor`, `SignIn`, `QuickLock`, `Passkey`, `SecurityAlert`, `SecurityEvent` ও `TrustedPerson` ব্যক্তিগত backup ("My data")-এ যায় না। পুরো সিস্টেমের backup-এ এগুলো app-এর টেবিল হিসেবে থাকে — backup ফাইল গোপন রাখুন। অ্যাপের key (`TwoFactor.secret`) সেখানেও encrypted।

## ইমেইল বদলানো

- পাসওয়ার্ড লাগে; বদলালে **আগের** ঠিকানায় খবর যায়।
- two-step চালু থাকলে আগে নতুন ঠিকানায় কোড যায়, সেটা লিখলে তবেই বদলায় (`two_factor_new_email`)।
