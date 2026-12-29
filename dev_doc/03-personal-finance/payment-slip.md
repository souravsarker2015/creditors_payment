# একটা লেনদেনের রসিদ

২৯ ডিসেম্বর ২০২৬-এ বানানো। `/core/slip/<creditor|debtor|shop>/<entry>/` (`slip`, [core/slip.py](../../apps/core/slip.py)): কে কাকে কত দিল, অঙ্কে ও কথায়, আর এর পরে কত বাকি।

- **ঢোকার পথ**: পাওনাদার, দেনাদার বা দোকানের পাতায় এন্ট্রির পাশে ⋮ → "Slip or message" (`row_menu.html`-এর `slip_url`)।
- নাম বদলায় কী হয়েছে তা দেখে (`_words`): টাকা দিলে "Payment slip", পেলে "Money receipt", বাকিতে কিনলে "Bought on credit"।
- **"এর পরে বাকি" ওই এন্ট্রির ঠিক পরের ব্যালান্স** (`running_balances`), আজকের নয়। বেশি দেওয়া হলে "Paid too much"।
- **তৈরি বার্তা** WhatsApp, SMS বা কপির জন্য, বাংলা বা ইংরেজিতে (`nudges.language`)। অ্যাপ নিজে কিছু পাঠায় না। [নিজের কথা](your-own-words.md) লেখা থাকলে সেটা যায়।
- PDF ও Excel: `look="slip"`, শুরু থেকেই খাড়া কাগজ। নিজের লেখা, রং, সই [ফাইল সাজানোর পাতা](../07-platform/file-looks.md) থেকে।
- কথায় অঙ্ক: [core/inwords.py](../../apps/core/inwords.py), কোটি-লাখ-হাজার-শত ধরে, বাংলা ও ইংরেজি, পয়সাসহ।
- রসিদ নম্বর `C-00012` ধরনের: প্রথম অক্ষর ধরন, বাকিটা এন্ট্রির `pk`। Backup থেকে ফেরালে `pk` বদলায়, তাই নম্বরও বদলাতে পারে। আলাদা করে কিছু রাখা হয় না।

টেস্ট: [test_slip.py](../../apps/core/tests/test_slip.py)
