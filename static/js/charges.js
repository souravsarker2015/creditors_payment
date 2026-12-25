/* What a charge comes to, on the page — the same sums as Charge.fee in apps/cards/charges.py (a test compares the two).
   c: Charge.js(); amount: taka; day: "2026-12-25" (empty: today). */
(function () {
  "use strict";
  function round(x) { return Math.round((x + 1e-9) * 100) / 100; }
  function today() { var d = new Date(); return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); }
  function offerOn(c, day) { return c.offer !== undefined && (!c.from || c.from <= day) && (!c.until || c.until >= day); }
  window.moveFee = function (c, amount, day) {
    amount = Number(amount) || 0;
    if (!c || amount <= 0) return 0;
    day = day || today();
    var fee;
    if (offerOn(c, day)) fee = amount * c.offer / 100;
    else {
      var before = (c.before || {})[day.slice(0, 7)] || 0, counted = amount - Math.max((c.free || 0) - before, 0);
      if (counted <= 0) return 0;
      fee = counted * c.rate / 100 + (c.fixed || 0);
      if (c.min) fee = Math.max(fee, c.min);
      if (c.max && (!c.cap || before + amount <= c.cap)) fee = Math.min(fee, c.max);
    }
    return round(fee * (100 + (c.vat || 0)) / 100);
  };
  /* the % for the fee box on that day: the offer's, while it runs */
  window.moveRate = function (c, day) { return !c ? 0 : offerOn(c, day || today()) ? c.offer : c.rate; };
  window.takaText = function (v) {
    var neg = v < 0, r = Math.round(Math.abs(v) * 100) / 100, whole = Math.abs(r - Math.round(r)) < 0.005;
    return (neg ? "−" : "") + "৳" + r.toLocaleString("en-IN", { minimumFractionDigits: whole ? 0 : 2, maximumFractionDigits: 2 });
  };
})();
