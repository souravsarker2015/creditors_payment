# EMI

কার্ডের দেনার একটি অংশ মাসিক কিস্তিতে রূপান্তর।

## `EmiPlan`

`card`, `title`, `amount`, `months` (২–৬০), `rate` (বার্ষিক %), `fee` (processing), `start`, `closed_on` (আগে শোধ), `note`।

## হিসাব

```
i = rate / 1200
কিস্তি = amount × i / (1 − (1+i)^−months)     (i = 0 হলে amount / months)
প্রতি মাসে: interest = বাকি × i ;  principal = কিস্তি − interest
শেষ কিস্তি বাকি সবটা নেয়
```

## ledger-এ কী ঘটে

| ঘটনা | মোট দেনা (`owed`) | বিলে আসা (`billable`) |
|---|---|---|
| processing fee | + fee | + fee |
| EMI-তে রূপান্তর (`emi_move`) | 0 | − amount |
| প্রতি কিস্তি (`emi_inst`) | + শুধু সুদ | + principal + সুদ |
| আগে শোধ (`emi_close`) | 0 | + বাকি principal |

অর্থাৎ EMI করলে মোট দেনা বদলায় না, শুধু **কবে দিতে হবে** বদলায়।

- রূপান্তর যদি বিলের শেষ দিনে হয়, প্রথম কিস্তি পরের বিলে।
- কিস্তির তারিখ ধরা হয় বিলের cutoff দিনে।
- `payoff/` — `closed_on` বসে, বাকি টাকা পরের বিলে; `reopen` দিলে আবার চালু।
