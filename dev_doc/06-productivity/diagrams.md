# Diagram

URL: `diagrams/` — কোড: [diagrams.py](../../apps/productivity/diagrams.py); JS: `diagrams.js`, `drawing.js`, `drawmodel.js`

## মডেল

`Diagram`, `DiagramVersion`।

## দুই ধরনের সংরক্ষণ

| ধরন | কোথায় |
|---|---|
| Mind map, system design board, মুক্ত drawing | `data` (JSON: node, edge) |
| অন্য সব (flowchart, sequence, state, class, ER…) | `source` — Mermaid text, ব্রাউজারে আঁকা হয় |

## নিরাপত্তা ও সীমা

ব্রাউজার থেকে আসা সব কিছু সার্ভারে যাচাই হয় (`clean_data`, `clean_preview`):

| সীমা | মান |
|---|---|
| Mermaid text | ১,০০,০০০ অক্ষর |
| shape JSON | ১ MB |
| preview SVG | ৮,০০,০০০ byte |
| item | ৩,০০০ |
| label | ৫০০ অক্ষর |

link কেবল `http(s):`, `mailto:` বা সাইটের ভেতরের path; রং কেবল hex। preview SVG আলাদা URL থেকে "ছবি" হিসেবে দেওয়া হয়, তাই পাতায় script ঢুকতে পারে না। **এই যাচাই শিথিল করবেন না।**

## অন্যান্য

- স্বয়ংক্রিয় version সর্বোচ্চ প্রতি ১০ মিনিটে; আগেরটি ফিরিয়ে আনা যায়।
- Mind map ↔ outline text; শাখা থেকে task।
