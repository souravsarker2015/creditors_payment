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
- মেনুতে নতুন পাতা: `templates/partials/nav_sections.html`।

## অনুবাদ (বাংলা)

- সব দৃশ্যমান লেখা `gettext` / `{% trans %}`-এ।
- এই মেশিনে `msgfmt` নেই: `locale/bn/LC_MESSAGES/django.po`-তে হাতে যোগ করুন এবং Python দিয়ে `django.mo` আবার তৈরি করুন।
- Django-র নিজের যে বার্তার বাংলা নেই সেগুলো [django_messages.py](../../apps/core/django_messages.py)-তে।
- বাংলায় form-এর তারিখ `YYYY-MM-DD` থাকে (`config/formats`) — date picker-এর জন্য।
- ডেটাবেসের নাম যেখানে দ্বিভাষিক: `name` + `name_bn` → `display_name`।
