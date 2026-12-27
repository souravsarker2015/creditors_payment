# ব্যবসা (Farm) core: access, role, সাধারণ নিয়ম

URL: `/business/` — কোড: [apps/business/core/](../../apps/business/core/)

ব্যক্তিগত অংশের টেবিলে হাত না দিয়ে আলাদা app-গুচ্ছ; সংযোগ কেবল `User`-এর মাধ্যমে।

## দুটি আলাদা প্রশ্ন

| প্রশ্ন | উত্তর দেয় | কে ঠিক করেন |
|---|---|---|
| এই ব্যক্তি অংশটি **খুলতে** পারবেন? | `UserDashboardAccess` | সাইট admin |
| খামারের ভেতরে **কী** করতে পারবেন? | `Membership.role` | খামারের মালিক |

superuser সব পারেন।

### Role ও capability ([access.py](../../apps/business/core/access.py))

| capability | owner | manager | data_entry | viewer |
|---|---|---|---|---|
| `enter_data` | ✔ | ✔ | ✔ | |
| `delete` (ও restore) | ✔ | ✔ | | |
| `view_reports` | ✔ | ✔ | | ✔ |
| `view_finance` | ✔ | ✔ | | |
| `manage_settings` | ✔ | ✔ | | |
| `manage_team` | ✔ | | | |

role প্রতি খামারে আলাদা; তাই Django Group ব্যবহার হয়নি।

### উপরের বার ও "All" বাক্স (২৮ ডিসেম্বর ২০২৬)

খামারের সব পাতা [nav.py](../../apps/business/core/nav.py)-র `GROUPS`-এ: বার, "All" বাক্স ও খোঁজা সেখান থেকেই আসে। নতুন পাতা যোগ করলে একটি লাইন লিখুন, শেষে view যে capability চায় সেটি; ভুল দিলে `test_page_bar_farm_work.py` ধরবে। নিয়ম: [page-bar.md](../07-platform/page-bar.md)।

### প্রতিটি view-তে

```python
@business_access_required(capability="delete")
def some_view(request, pk):
    obj = get_object_or_404(Model, pk=pk, business=request.business)
```

decorator তিনটি কাজ করে: dashboard access না থাকলে 403, খামার না থাকলে `business:setup`, capability না থাকলে 403; `request.business` ও `request.membership` বসায়।

**নিয়ম:** সব query-তে `business=request.business` থাকতে হবে। টাকার অঙ্ক দেখানোর আগে `view_finance` যাচাই করুন।

## `Business`

`name`, `owner`, `phone`, `address`, `latitude`/`longitude` (আবহাওয়ার জন্য), `share_costs` (পুরো খামারের খরচ পুকুরে ভাগ: `area` / `equal` / `none`)।

`create_business()` — মালিকের Membership, standard unit ও প্রতিটি app-এর starter data (`seed_all`) তৈরি করে।

একজন একাধিক খামারে থাকতে পারেন; বাছাই করা খামার session-এ (`business_id`)।

## `BusinessBaseModel`

প্রায় সব ব্যবসা-রেকর্ড এটি থেকে:

- `business`, `created_at/by`, `updated_at/by` (by স্বয়ংক্রিয়), `is_active`, `notes`
- soft delete: `is_deleted`, `deleted_at`; `soft_delete()`, `restore()`
- `objects` — মোছা রেকর্ড লুকায়; `all_objects` — সব

> ব্যক্তিগত অংশের `apps/trash` এখানে ব্যবহার হয় না; ব্যবসার নিজস্ব soft delete আছে। reverse relation (`cycle.stockings`) দিয়ে পড়লে মোছা রেকর্ড আসছে কিনা খেয়াল করুন — `base_manager_name = "all_objects"`।

## Unit

`weight` (base kg), `count` (pcs), `volume` (L), `area` (decimal/শতক), `other`। প্রতিটি unit-এর `factor` = base unit-এ কত। ১ মণ = ৪০ kg (পরিবর্তনযোগ্য)।

`QuantityMixin`: `quantity` + `unit` রাখে এবং `base_quantity = quantity × factor` সেভ করে — রিপোর্টে মণ, kg, গ্রাম একসাথে যোগ হয়।

base unit মোছা যায় না; মোছা unit restore করতে একই symbol ফাঁকা থাকতে হবে।

## Audit log

`AuditLog` — কে, কখন, কোন রেকর্ড create/update/delete/restore, কী বদল ([signals.py](../../apps/business/core/signals.py), [audit.py](../../apps/business/core/audit.py))। বর্তমান user middleware থেকে আসে। দেখা: activity পাতা (`manage_settings`)।

## Middleware (`DashboardMiddleware`)

- session-এ `active_dashboard` (personal / business / productivity)।
- login-এর পরপর default dashboard-এ পাঠায়।
- personal access নেই এমন কেউ ব্যক্তিগত পাতায় গেলে অন্য dashboard-এ পাঠায়, নাহলে 403।
- `/accounts/`, `/search/`, `/receipts/`, static ইত্যাদি বাদ।

## টিম

- মালিক নতুন login বানাতে পারেন বা বিদ্যমান user যোগ করতে পারেন।
- `account_created=True` হলেই মালিক তার password বদলাতে পারেন; নিজে অ্যাকাউন্ট খোলা কারো password কখনো নয়।
- মালিকের role বদলানো বা তাঁকে সরানো যায় না।

## Admin পাতা

সাইট staff কোন user কোন dashboard পাবেন তা ঠিক করেন (`access_admin_view`)।

## Export

`manage_team` (মালিক) — প্রতিটি রেকর্ড-ধরনের একটি CSV, zip ([export.py](../../apps/business/core/export.py))। মোছা রেকর্ড বাদ; সংযুক্ত রেকর্ড নাম ও নম্বরসহ। **নতুন model যোগ করলে export ও backup-এ যোগ করতে হবে** — [backup-restore](../07-platform/backup-restore.md)।

## টেস্ট

[apps/business/core/tests/](../../apps/business/core/tests/)
