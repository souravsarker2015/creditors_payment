# কার্ডের কাগজপত্র

বানানো হয়েছে ২ জানুয়ারি ২০২৭। URL: `/cards/papers/` (`card_papers`), `papers/add/`, `papers/<id>/edit/`, `papers/<id>/delete/`

কোড: [papers.py](../../apps/cards/papers.py), view `bank_views.papers_view`, `paper_form_view`, form `CardPaperForm`।

## ডেটা (`CardPaper`, migration `cards/0057`)

| ঘর | কী |
|---|---|
| `card` | কার কাগজ |
| `kind` | `agree` চুক্তি, `fees` ফি-র তালিকা, `closed` বন্ধের চিঠি, `other` অন্য (`title` লাগে) |
| `file` | ছবি বা PDF; ব্যক্তিগত রসিদের একই জায়গায়, শুধু মালিক দেখেন ([receipts.py](../../apps/core/receipts.py), kind `card-paper`) |
| `place` | কাগজটা কোথায় আছে। ছবি না দিলে এটা লাগে |
| `date`, `note` | ঐচ্ছিক |

- চালু কার্ডে দুটো ঘর ফাঁকা দেখায় (চুক্তি, ফি), বন্ধ কার্ডে একটা (বন্ধের চিঠি)। চিঠি ছাড়া বন্ধ কার্ড সবার আগে।
- মুছলে "Recently deleted"-এ যায়, ছবিসহ ফেরে। Backup-এ আছে।
- কার্ডের ছবি বা PIN রাখতে মানা করা হয়।

## বন্ধের চিঠি না এলে

- কার্ড বন্ধ লেখার পর `card_close` পাতা জিজ্ঞেস করে চিঠি এসেছে কি না: ছবি রাখুন, বা `letter.closing_proof` চিঠি দিয়ে চেয়ে নিন।
- bell: `closepaper:<card>:<n>` — বন্ধের `ASK_AFTER` (১৪) দিন পর থেকে, প্রতি `card_dispute_days` দিনে, `ASK_FOR` (১৮৩) দিন পর্যন্ত। চিঠি রাখলেই থামে।

## Test

[test_with_the_bank.py](../../apps/cards/tests/test_with_the_bank.py) (`Papers`)
