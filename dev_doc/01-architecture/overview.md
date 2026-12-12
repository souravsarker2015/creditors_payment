# প্রকল্পের গঠন

FinTrack — একটি Django অ্যাপ, তিনটি আলাদা অংশ (dashboard):

| অংশ | URL | কোড |
|---|---|---|
| ব্যক্তিগত ও ঘর | `/` | `apps/creditors`, `debtors`, `shops`, `contributors`, `income`, `expense`, `household`, `wallets`, `budgets`, `goals`, `plans`, `zakat`, `cards`, `overview` |
| ব্যবসা (মাছের খামার) | `/business/` | `apps/business/*` |
| Productivity | `/work/` | `apps/productivity` |

সাধারণ: `apps/accounts` (login, পছন্দ), `apps/core` (backup, offline, search, utility), `apps/trash`।

## মালিকানা

- ব্যক্তিগত ও productivity: record-এ `user`/`owner`।
- ব্যবসা: record-এ `business`; অনুমতি `Membership.role`।

## মূল নীতি

1. ব্যালেন্স, স্টক, বাকি, schedule **হিসাব করা হয়, সংরক্ষিত নয়**।
2. একটি টাকা একবারই লেখা হয়।
3. ডিলিট ফেরানো যায় (trash বা soft delete)।
4. backup সবকিছু বহন করে।
5. ইংরেজি ও বাংলা দুটোই।

## Request-এর পথ (middleware, ক্রমানুসারে)

`Security` → `GZip` → `DataVersion` (freshness) → `Session` → `Locale` → `Common` → `CSRF` → `Auth` → `Messages` → `TwoFactorPolicy` → `SignIn` → `Offline` → `Dashboard` (business) → `CardAlert` → `XFrameOptions` → `BadInput`

## গুরুত্বপূর্ণ ফাইল

- [config/settings/base.py](../../config/settings/base.py), [config/urls.py](../../config/urls.py)
- [templates/](../../templates/) — `base.html`, partial
- [static/](../../static/) — CSS, JS
- [locale/](../../locale/) — বাংলা অনুবাদ
