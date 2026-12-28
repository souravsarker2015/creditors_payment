# Front end ও অনুবাদ

## Front end

- **Tailwind আগে থেকে build করা** `static/css/tailwind.css` (commit করা)। template-এ নতুন class দিলে:

  ```bash
  python manage.py tailwind          # একবার
  python manage.py tailwind --watch
  python manage.py tailwind --check  # পুরনো হলে fail
  ```

- **Alpine.js** — পাতার ভেতরের interaction।
- **HTMX** — search/filter-এ কেবল তালিকা বদল (`partials/live_search.html`, `id="results"`)।
- নিজস্ব CSS `static/css/app.css`; JS `static/js/`।
- **একটি class নাম শুধু এক জায়গার।** `app.css`-এ অন্য কোথাও আছে এমন নাম নিলে দুই পাতাই নষ্ট হয় (Money report-এর মাস বাছার বার এভাবে চ্যাপ্টা হয়ে গিয়েছিল, ২৯ ডিসেম্বর ২০২৬)। `test_frontend.py`-এর `test_a_class_name_belongs_to_one_part_of_the_app` ধরে; ইচ্ছা করে বাড়ানো নামগুলো `ADDED_TO`-তে।
- সব পাতায় একই অংশ একবারই আঁকা হয় (`{% kept %}`, `{% again %}`) — [shared-utilities.md](../07-platform/shared-utilities.md)।
- মেনুতে নতুন পাতা: `templates/partials/nav_sections.html`।

### ⋮ মেনু (row-এর action)

- [menus.js](../../static/js/menus.js) প্রতিটা খোলা `.menu`-কে পর্দায় বসায়: জায়গা না থাকলে উপরে/নিচে উল্টায়, লম্বা হলে ভেতরে scroll, আর যে box কেটে দেয় (`overflow` সহ card) তার বাইরে তুলে আনে।
- খোলা মেনুর পূর্বপুরুষ যাদের `z-index` আছে তাদের `.menu-raised` (56) দেওয়া হয় — না হলে নিচের row-গুলো (যেমন `.cc-row .ledger-end { z-index: 2 }`) মেনুর উপরে আঁকা হয় এবং মেনু স্বচ্ছ দেখায়। এটা click **capture**-এ শোনে, তাই বোতামে `@click.stop` থাকলেও কাজ করে; তবু মেনুর বোতামে `.stop` দেবেন না — তাতে অন্য খোলা মেনু (`@click.outside`) বন্ধ হয় না।
- মেনু আছে এমন card-এ `overflow: hidden` দেবেন না (মেনু কেটে যায়); ছবি/ব্যান্ডের কোণ গোল করতে হলে সেই ভেতরের অংশেই `overflow: hidden` + `border-radius` দিন (যেমন `.pond-photo`)।
- `cards/_menu.html`-এ "Stop using / Use again" দেখায় কেবল `toggle_url` **ও** `active` দুটোই দিলে — পাতার উপরের `{% url … as toggle_url %}` যেন row-এর মেনুতে চলে না আসে।
- নতুন popover/panel বানালে `<dialog popover>` ব্যবহার করুন (top layer — কিছু উপরে আসে না); উদাহরণ [nav-calendar](../07-platform/nav-calendar.md)।

## অনুবাদ (বাংলা)

- সব দৃশ্যমান লেখা `gettext` / `{% trans %}`-এ।
- এই মেশিনে `msgfmt` নেই: `locale/bn/LC_MESSAGES/django.po`-তে হাতে যোগ করুন এবং Python দিয়ে `django.mo` আবার তৈরি করুন।
- Django-র নিজের যে বার্তার বাংলা নেই সেগুলো [django_messages.py](../../apps/core/django_messages.py)-তে।
- বাংলায় form-এর তারিখ `YYYY-MM-DD` থাকে (`config/formats`) — date picker-এর জন্য।
- ডেটাবেসের নাম যেখানে দ্বিভাষিক: `name` + `name_bn` → `display_name`।
