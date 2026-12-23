/* FinTrack calculator
   --------------------------------------------------------------------------
   One floating calculator for every page (templates/partials/calculator.html).
   - Expression engine: a tiny recursive-descent parser, no eval(). Percent
     follows the business-calculator convention: `500 + 15%` = 575,
     `500 - 10%` = 450, `2000 × 5%` = 100, a lone `15%` = 0.15.
   - History: kept in this browser only, per user, for HISTORY_DAYS, capped at
     HISTORY_MAX entries, and wiped on logout (see base.html).
   - "Insert" writes the result into the amount field you last focused.
   - Tools: money (discount, VAT, profit, split), loans & savings (interest,
     EMI, DPS), bazar & farm (rate × quantity, units, cash count) and amount
     in words for cheques. Bangla digits (০–৯) are accepted everywhere.
   ========================================================================== */
(function () {
  "use strict";

  var HISTORY_MAX = 30;
  var HISTORY_DAYS = 7;
  var POS_KEY = "ft-calc-pos";
  var TOOL_KEY = "ft-calc-tool";
  var MON_KEY = "ft-calc-mon";
  var SCI_KEY = "ft-calc-sci";     // "1": the scientific keys are out
  var DEG_KEY = "ft-calc-deg";     // "0": angles in radians
  var NOTES = ["1000", "500", "200", "100", "50", "20", "10", "5", "2", "1"];   // Bangladeshi notes and coins

  // Bangla digits typed on a Bangla keyboard count as ordinary digits.
  function ascii(v) {
    return String(v).replace(/[০-৯]/g, function (d) { return String(d.charCodeAt(0) - 0x09E6); });
  }
  function store(key, value) { try { localStorage.setItem(key, value); } catch (e) { /* storage off */ } }
  function recall(key) { try { return localStorage.getItem(key); } catch (e) { return null; } }

  // Units, in the base unit of their kind: kg for weight, decimal (shotok) for
  // land. A mon is what the farm says (40 kg in most places); a seer is 1/40 mon.
  // Land as reckoned in most of Bangladesh: 1 bigha = 33 decimal = 20 katha.
  function unitTable(monKg) {
    return {
      weight: [["g", 0.001], ["kg", 1], ["seer", monKg / 40], ["mon", monKg], ["ton", 1000]],
      land: [["sqft", 1 / 435.6], ["katha", 1.65], ["dec", 1], ["bigha", 33], ["acre", 100], ["ha", 247.105]],
    };
  }

  // ---- amount in words (Bangladeshi lakh / crore) ---------------------------
  var EN_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
    "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"];
  var EN_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"];
  var BN = ("শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চৌদ্দ পনেরো ষোলো সতেরো আঠারো উনিশ " +
    "বিশ একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আটাশ উনত্রিশ ত্রিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ ঊনচল্লিশ " +
    "চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ ঊনপঞ্চাশ পঞ্চাশ একান্ন বায়ান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন ঊনষাট " +
    "ষাট একষট্টি বাষট্টি তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি ঊনসত্তর সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর ঊনআশি " +
    "আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি অষ্টাশি ঊননব্বই নব্বই একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই").split(" ");

  function enTwo(n) { return n < 20 ? EN_ONES[n] : EN_TENS[Math.floor(n / 10)] + (n % 10 ? "-" + EN_ONES[n % 10] : ""); }
  function bnTwo(n) { return n ? BN[n] : ""; }
  // Whole taka in words, crore / lakh / thousand / hundred; crores can be any size.
  function inWords(n, two, hundred, scales) {
    var out = [], crore = Math.floor(n / 1e7), rest = n % 1e7;
    if (crore) out.push(inWords(crore, two, hundred, scales) + " " + scales[0]);
    var lakh = Math.floor(rest / 1e5), thousand = Math.floor((rest % 1e5) / 1000), h = Math.floor((rest % 1000) / 100), r = rest % 100;
    if (lakh) out.push(two(lakh) + " " + scales[1]);
    if (thousand) out.push(two(thousand) + " " + scales[2]);
    if (h) out.push(two(h) + " " + hundred);
    if (r) out.push(two(r));
    return out.join(" ");
  }
  function takaWords(amount) {
    if (amount === null || !isFinite(amount) || amount < 0 || amount >= 1e15) return null;
    var paisa = Math.round(amount * 100), taka = Math.floor(paisa / 100);
    paisa = paisa % 100;
    var en = taka ? inWords(taka, enTwo, "Hundred", ["Crore", "Lakh", "Thousand"]) : "Zero";
    var bn = taka ? inWords(taka, bnTwo, "শত", ["কোটি", "লক্ষ", "হাজার"]) : BN[0];
    return {
      en: "Taka " + en + (paisa ? " and " + enTwo(paisa) + " Paisa" : "") + " Only",
      bn: bn + " টাকা" + (paisa ? " " + BN[paisa] + " পয়সা" : "") + " মাত্র",
    };
  }

  // ---- loans -------------------------------------------------------------
  // The monthly instalment of a reducing-balance loan.
  function emiOf(P, yearly, n) {
    var r = yearly / 1200;
    return r ? P * r * Math.pow(1 + r, n) / (Math.pow(1 + r, n) - 1) : P / n;
  }
  // Paying `pay` a month on `P` at `yearly`% (interest on what's left, each month): {months, interest} or null
  // when the payment never clears it. `minimum` (optional) works the payment out each month from what's owed.
  function payOff(P, yearly, pay, minimum) {
    var r = yearly / 1200, bal = P, months = 0, interest = 0;
    while (bal > 0.005 && months < 1200) {
      var i = bal * r, due = minimum ? minimum(bal) : pay;
      if (due <= i + 0.005 && !minimum) return null;
      interest += i;
      bal = bal + i - Math.min(due, bal + i);
      months++;
    }
    return months >= 1200 ? null : { months: months, interest: interest };
  }
  // The yearly rate (reducing balance) that gives this instalment: a flat-rate loan's real cost.
  function rateFor(P, n, emi) {
    if (emi * n <= P) return 0;
    var lo = 0, hi = 1000;
    for (var k = 0; k < 80; k++) {
      var mid = (lo + hi) / 2;
      if (emiOf(P, mid, n) > emi) hi = mid; else lo = mid;
    }
    return (lo + hi) / 2;
  }

  function round(n, dp) {
    var f = Math.pow(10, dp);
    return Math.round((n + Number.EPSILON) * f) / f;
  }

  // ---- expression engine --------------------------------------------------
  // Scientific words: sin cos tan (and asin acos atan), ln, log (base 10), sqrt / √, cbrt / ∛, abs,
  // the constants π and e, Ans (the last answer), x^y, n!. Angles in degrees unless opts.deg is false.
  var FUNCS = ["sin", "cos", "tan", "asin", "acos", "atan", "ln", "log", "sqrt", "cbrt", "abs"];
  var CONSTS = ["pi", "e", "ans"];

  function tokenize(src) {
    var s = ascii(src).replace(/,/g, "").replace(/[×*]/g, "*").replace(/[÷/]/g, "/").replace(/[−–]/g, "-")
      .replace(/π/g, " pi ").replace(/√/g, " sqrt ").replace(/∛/g, " cbrt ").replace(/²/g, "^2").replace(/³/g, "^3")
      .replace(/sin⁻¹/g, "asin").replace(/cos⁻¹/g, "acos").replace(/tan⁻¹/g, "atan");
    var out = [], i = 0;
    while (i < s.length) {
      var c = s[i];
      if (c === " ") { i++; continue; }
      if (/[0-9.]/.test(c)) {
        var j = i;
        while (j < s.length && /[0-9.]/.test(s[j])) j++;
        var raw = s.slice(i, j);
        if ((raw.match(/\./g) || []).length > 1 || raw === ".") throw new Error("syntax");
        out.push({ t: "num", v: parseFloat(raw) });
        i = j; continue;
      }
      if (/[a-zA-Z]/.test(c)) {
        var k = i;
        while (k < s.length && /[a-zA-Z]/.test(s[k])) k++;
        var word = s.slice(i, k).toLowerCase();
        i = k;
        // "x" (and a run of them) is the times sign, as on a phone keyboard
        if (/^x+$/.test(word)) { for (var q = 0; q < word.length; q++) out.push({ t: "*" }); continue; }
        if (FUNCS.indexOf(word) !== -1) out.push({ t: "fn", v: word });
        else if (CONSTS.indexOf(word) !== -1) out.push({ t: "id", v: word });
        else throw new Error("syntax");
        continue;
      }
      if ("+-*/%()^!".indexOf(c) !== -1) { out.push({ t: c }); i++; continue; }
      throw new Error("syntax");
    }
    return out;
  }

  function factorial(n) {
    if (n < 0 || n !== Math.floor(n) || n > 170) throw new Error("range");
    var f = 1;
    for (var i = 2; i <= n; i++) f *= i;
    return f;
  }

  function evaluate(src, opts) {
    opts = opts || {};
    var deg = opts.deg !== false, ans = opts.ans || 0;
    var toks = tokenize(src), p = 0;
    if (!toks.length) throw new Error("empty");
    function peek() { return toks[p] && toks[p].t; }
    function toRad(x) { return deg ? x * Math.PI / 180 : x; }
    function fromRad(x) { return deg ? x * 180 / Math.PI : x; }
    function call(name, x) {
      switch (name) {
        case "sin": return Math.sin(toRad(x));
        case "cos": return Math.cos(toRad(x));
        case "tan": {
          if (deg && Math.abs(((x % 180) + 180) % 180 - 90) < 1e-9) throw new Error("range");
          return Math.tan(toRad(x));
        }
        case "asin": if (x < -1 || x > 1) throw new Error("range"); return fromRad(Math.asin(x));
        case "acos": if (x < -1 || x > 1) throw new Error("range"); return fromRad(Math.acos(x));
        case "atan": return fromRad(Math.atan(x));
        case "ln": if (x <= 0) throw new Error("range"); return Math.log(x);
        case "log": if (x <= 0) throw new Error("range"); return Math.log10(x);
        case "sqrt": if (x < 0) throw new Error("range"); return Math.sqrt(x);
        case "cbrt": return Math.cbrt(x);
        case "abs": return Math.abs(x);
      }
      throw new Error("syntax");
    }

    // expr := term (('+'|'-') term)*   — `a + b%` means a + a·b/100
    function expr() {
      var left = term().v;
      while (peek() === "+" || peek() === "-") {
        var op = toks[p++].t, r = term();
        var rv = r.pct ? left * r.v : r.v;
        left = op === "+" ? left + rv : left - rv;
      }
      return left;
    }
    // term := unary (('*'|'/') unary | unary)*  — "2π", "3(4)", "2 sin 30": side by side means times.
    function term() {
      var f = unary(), v = f.v, pct = f.pct;
      for (;;) {
        var t = peek();
        if (t === "*" || t === "/") {
          p++;
          var r = unary().v;
          if (t === "/" && r === 0) throw new Error("div0");
          v = t === "*" ? v * r : v / r;
        } else if (t === "num" || t === "id" || t === "fn" || t === "(") {
          v = v * unary().v;
        } else break;
        pct = false;
      }
      return { v: v, pct: pct };
    }
    // unary := ('-'|'+') unary | power — so −2^2 is −4, as on paper
    function unary() {
      if (peek() === "-") { p++; var u = unary(); return { v: -u.v, pct: u.pct }; }
      if (peek() === "+") { p++; return unary(); }
      var v = postfix(), pct = false;
      if (peek() === "^") {
        p++;
        var e = unary().v;               // right to left: 2^3^2 = 2^9
        v = Math.pow(v, e);
        if (!isFinite(v) || isNaN(v)) throw new Error("range");
      }
      while (peek() === "%") { p++; v = v / 100; pct = true; }
      return { v: v, pct: pct };
    }
    function postfix() {
      var v = primary();
      while (peek() === "!") { p++; v = factorial(v); }
      return v;
    }
    function primary() {
      var t = toks[p++];
      if (!t) throw new Error("syntax");
      if (t.t === "num") return t.v;
      if (t.t === "id") return t.v === "pi" ? Math.PI : t.v === "e" ? Math.E : ans;
      if (t.t === "fn") {
        var arg;
        if (peek() === "-") { p++; arg = -postfix(); } else arg = postfix();
        return call(t.v, arg);
      }
      if (t.t === "(") {
        var v = expr();
        if (peek() === ")") p++; // tolerate a missing closing bracket
        return v;
      }
      throw new Error("syntax");
    }

    var result = expr();
    if (p < toks.length) throw new Error("syntax");
    if (isNaN(result)) throw new Error("range");
    if (!isFinite(result)) throw new Error("div0");
    if (Math.abs(result) < 1e-12) return 0;
    if (Math.abs(result) < 1e-4 || Math.abs(result) >= 1e15) return Number(result.toPrecision(12));
    return round(result, 10);
  }

  // Best-effort preview while typing: ignore a dangling operator/bracket/function.
  function preview(src, opts) {
    var s = src.trim();
    while (s && /([+\-×÷*/(−^]|sin⁻¹|cos⁻¹|tan⁻¹|[a-zA-Z√∛]+)$/.test(s)) s = s.replace(/([+\-×÷*/(−^]|sin⁻¹|cos⁻¹|tan⁻¹|[a-zA-Z√∛]+)$/, "").trim();
    if (!s) return null;
    try { return evaluate(s, opts); } catch (e) { return null; }
  }

  function fmt(n, dp) {
    if (n === null || n === undefined || !isFinite(n)) return "";
    var a = Math.abs(n);
    if (dp === undefined && a && (a >= 1e15 || a < 1e-4)) return Number(n).toExponential(8).replace(/\.?0+e/, "e").replace("e+", "×10^").replace("e-", "×10^-");
    return Number(n).toLocaleString("en-IN", { maximumFractionDigits: dp === undefined ? 6 : dp });
  }
  function money(n) { return "৳" + fmt(n, 2); }

  // ---- amount-field targeting ----------------------------------------------
  var lastField = null;
  function isAmountField(el) {
    return el && el.tagName === "INPUT" && !el.closest(".calc") && !el.disabled && !el.readOnly &&
      (el.type === "number" || el.inputMode === "decimal");
  }
  document.addEventListener("focusin", function (e) {
    if (isAmountField(e.target)) lastField = e.target;
  });
  function fieldLabel(el) {
    var label = el.id && document.querySelector('label[for="' + el.id + '"]');
    var text = label ? label.textContent : (el.getAttribute("aria-label") || el.name || "");
    return text.replace(/\(.*?\)|\*/g, "").replace(/\s+/g, " ").trim();
  }

  window.FTCalc = { evaluate: evaluate, takaWords: takaWords, emiOf: emiOf, payOff: payOff, rateFor: rateFor }; // for quick console checks

  document.addEventListener("alpine:init", function () {
    Alpine.data("calculator", function (cfg) {
      return {
        open: false,
        tab: "calc",
        sci: false,     // the scientific keys
        deg: true,      // angles in degrees (else radians)
        second: false,  // "2nd": sin → sin⁻¹, ln → eˣ…
        ans: 0,         // the last answer, for "Ans"
        expr: "",
        result: null,   // last "=" result, shown big until the expression changes
        error: "",
        history: [],
        target: null,
        targetLabel: "",
        tool: null,     // null: the list of tools
        t: {            // tool inputs
          price: "", off: "",
          vatAmount: "", vatRate: "15", vatMode: "add",
          cost: "", sell: "",
          splitTotal: "", people: "2",
          principal: "", rate: "", months: "12",
          emiAmount: "", emiRate: "", emiMonths: "12", emiMode: "emi", emiBudget: "", emiFee: "", emiYearly: true,
          preBalance: "", preRate: "", preMonths: "", preExtra: "", preLump: "",
          flatAmount: "", flatRate: "", flatMonths: "12",
          fdrAmount: "", fdrRate: "", fdrMonths: "12", fdrMode: "grow", fdrTax: "10", fdrCharge: "",
          goalTarget: "", goalYears: "3", goalRate: "", goalHave: "",
          minBalance: "", minRate: "", minPct: "5", minFloor: "500", minFixed: "",
          cashAmount: "", cashFee: "2.5", cashVat: "15", cashRate: "", cashDays: "30",
          dpsAmount: "", dpsRate: "", dpsYears: "5",
          qty: "", qtyUnit: "kg", unitRate: "", rateUnit: "mon",
          convKind: "weight", convValue: "", convFrom: "mon",
          cash: {},
          wordsAmount: "",
        },
        monKg: "40",
        notes: NOTES,
        pos: null,
        savedPos: false,
        key: "ft-calc-history:" + cfg.user,

        init() {
          this.loadHistory();
          this.sci = recall(SCI_KEY) === "1";
          this.deg = recall(DEG_KEY) !== "0";
          try { this.pos = JSON.parse(localStorage.getItem(POS_KEY) || "null"); } catch (e) { this.pos = null; }
          this.savedPos = !!this.pos;
          var tool = recall(TOOL_KEY);
          this.tool = tool && cfg.i18n.toolNames[tool] ? tool : null;
          // The mon: what you last set, else this farm's, else 40 kg.
          var farmMon = parseFloat(cfg.monKg);
          this.monKg = recall(MON_KEY) || (farmMon > 0 ? String(farmMon) : "40");
          this.$watch("monKg", function (v) { if (parseFloat(ascii(v)) > 0) store(MON_KEY, ascii(v)); });
          var self = this;
          window.addEventListener("keydown", function (e) {
            if (e.altKey && !e.ctrlKey && !e.metaKey && e.code === "KeyC") { e.preventDefault(); self.toggle(); }
          });
          window.addEventListener("resize", function () { self.clampPos(); });
        },

        // ---- open / close ----
        toggle() { this.open ? this.close() : this.show(); },
        show() {
          this.target = isAmountField(lastField) && document.body.contains(lastField) ? lastField : null;
          this.targetLabel = this.target ? fieldLabel(this.target) : "";
          this.open = true;
          this.loadHistory();
          this.$nextTick(() => {
            this.avoidTarget();
            this.clampPos();
            if (this.tab === "calc" && this.$refs.expr) this.$refs.expr.focus({ preventScroll: true });
          });
        },
        close() { this.open = false; },
        get isSheet() { return window.matchMedia("(max-width: 639.98px)").matches; },

        // ---- keypad ----
        get opts() { return { deg: this.deg, ans: this.ans }; },
        get live() { return this.error ? null : preview(this.expr, this.opts); },
        setSci(on) { this.sci = on; store(SCI_KEY, on ? "1" : "0"); this.$nextTick(() => this.focusExpr()); },
        toggleDeg() { this.deg = !this.deg; store(DEG_KEY, this.deg ? "1" : "0"); this.focusExpr(); },
        // A scientific key: what it writes. Functions open a bracket; powers and n! work on what's before them.
        sciKeys() {
          var s = this.second;
          return [
            ["2nd", "mode"], [s ? "sin⁻¹" : "sin", "fn"], [s ? "cos⁻¹" : "cos", "fn"], [s ? "tan⁻¹" : "tan", "fn"], [this.deg ? "Deg" : "Rad", "mode"],
            [s ? "eˣ" : "ln", "fn"], [s ? "10ˣ" : "log", "fn"], [s ? "∛" : "√", "fn"], [s ? "x³" : "x²", "post"], ["xʸ", "post"],
            ["1/x", "wrap"], ["n!", "post"], ["π", "const"], ["e", "const"], ["Ans", "const"],
          ];
        },
        sciPress(k) {
          this.error = "";
          if (k === "2nd") { this.second = !this.second; return this.focusExpr(); }
          if (k === "Deg" || k === "Rad") return this.toggleDeg();
          var write = { "sin": "sin(", "cos": "cos(", "tan": "tan(", "sin⁻¹": "sin⁻¹(", "cos⁻¹": "cos⁻¹(", "tan⁻¹": "tan⁻¹(",
                        "ln": "ln(", "log": "log(", "eˣ": "e^", "10ˣ": "10^", "√": "√(", "∛": "∛(",
                        "x²": "^2", "x³": "^3", "xʸ": "^", "n!": "!", "π": "π", "e": "e", "Ans": "Ans" }[k];
          var after = k === "x²" || k === "x³" || k === "xʸ" || k === "n!";
          if (this.result !== null) {
            // after "=": a power or n! works on the answer; anything else starts fresh
            this.expr = after || k === "1/x" ? fmt(this.result).replace(/,/g, "") : "";
            this.result = null;
          }
          if (k === "1/x") {
            this.expr = this.expr.trim() ? "1 ÷ (" + this.expr.trim() + ")" : "1 ÷ ";
          } else if (after && !this.expr.trim()) {
            return this.focusExpr();
          } else {
            this.expr += write;
          }
          if (this.second) this.second = false;
          this.focusExpr();
        },
        get display() {
          if (this.error) return this.error;
          if (this.result !== null) return fmt(this.result);
          var v = this.live;
          return v === null ? "" : fmt(v);
        },
        press(k) {
          this.error = "";
          if (k === "AC") { this.expr = ""; this.result = null; return this.focusExpr(); }
          if (k === "back") { this.expr = this.expr.replace(/\s*[+−×÷]\s*$|(sin|cos|tan)⁻¹\($|(sin|cos|tan|ln|log)\($|Ans$|.$/, ""); this.result = null; return this.focusExpr(); }
          if (k === "=") return this.equals();
          var isOp = "+−×÷%".indexOf(k) !== -1;
          if (this.result !== null) {
            // after "=": an operator continues from the answer, a digit starts fresh
            this.expr = isOp && k !== "%" ? fmt(this.result).replace(/,/g, "") : "";
            this.result = null;
          }
          if (isOp && k !== "%" && /[+−×÷]\s*$/.test(this.expr)) this.expr = this.expr.replace(/[+−×÷]\s*$/, "");
          if (isOp && k !== "%" && !this.expr && k !== "−") return this.focusExpr();
          this.expr += isOp && k !== "%" ? " " + k + " " : k;
          this.focusExpr();
        },
        focusExpr() {
          var el = this.$refs.expr;
          if (el && !this.isSheet) { el.focus({ preventScroll: true }); el.setSelectionRange(el.value.length, el.value.length); }
        },
        onType(e) {
          // keep the field to calculator characters; show × ÷ − as the user types * / -
          var v = ascii(e.target.value).replace(/\*/g, "×").replace(/\//g, "÷").replace(/-/g, "−").replace(/[^0-9.,+−×÷%() a-zA-Z^!π√∛²³⁻¹]/g, "");
          this.expr = v; this.result = null; this.error = "";
        },
        onKey(e) {
          if (e.key === "Enter" || e.key === "=") { e.preventDefault(); this.equals(); }
          else if (e.key === "Escape") { e.preventDefault(); this.close(); }
        },
        equals() {
          if (!this.expr.trim()) return;
          try {
            var v = evaluate(this.expr, this.opts);
            this.addHistory(this.expr.replace(/\s*([+−×÷*/])\s*/g, " $1 ").replace(/\*/g, "×").replace(/\//g, "÷").trim(), v);
            this.result = v;
            this.ans = v;
          } catch (err) {
            this.error = err.message === "div0" ? cfg.i18n.div0 : err.message === "range" ? cfg.i18n.range : cfg.i18n.invalid;
          }
        },

        // ---- the answer: copy / insert ----
        get answer() {
          if (this.result !== null) return this.result;
          return this.live;
        },
        copy(v) {
          var text = String(round(v, 2));
          if (navigator.clipboard) navigator.clipboard.writeText(text).then(function () { FT.toast(cfg.i18n.copied + " " + text); });
        },
        copyText(text) {
          if (text && navigator.clipboard) navigator.clipboard.writeText(text).then(function () { FT.toast(cfg.i18n.copied); });
        },
        insert(v) {
          if (!this.target || v === null || v === undefined) return;
          var val = round(v, 2);
          var el = this.target;
          el.value = val;
          el.dispatchEvent(new Event("input", { bubbles: true }));
          el.dispatchEvent(new Event("change", { bubbles: true }));
          el.classList.add("just-added");
          setTimeout(function () { el.classList.remove("just-added"); }, 1200);
          FT.toast(cfg.i18n.inserted.replace("{value}", fmt(val, 2)).replace("{field}", this.targetLabel));
          if (this.isSheet) this.close();
          else el.focus({ preventScroll: false });
        },

        // ---- history (this browser, this user, temporary) ----
        loadHistory() {
          var cutoff = Date.now() - HISTORY_DAYS * 864e5;
          try {
            var raw = JSON.parse(localStorage.getItem(this.key) || "[]");
            this.history = Array.isArray(raw) ? raw.filter(function (h) { return h && h.at > cutoff; }) : [];
          } catch (e) { this.history = []; }
        },
        saveHistory() {
          try { localStorage.setItem(this.key, JSON.stringify(this.history)); } catch (e) { /* storage off: session-only */ }
        },
        addHistory(expr, value, label) {
          if (this.history[0] && this.history[0].expr === expr && this.history[0].value === value) return;
          this.history.unshift({ expr: expr, value: value, label: label || "", at: Date.now() });
          this.history = this.history.slice(0, HISTORY_MAX);
          this.saveHistory();
        },
        removeHistory(i) { this.history.splice(i, 1); this.saveHistory(); },
        clearHistory() { this.history = []; this.saveHistory(); },
        reuse(h) { this.tab = "calc"; this.expr = h.expr; this.result = null; this.error = ""; this.$nextTick(() => this.focusExpr()); },
        useValue(v) { this.tab = "calc"; this.expr = String(round(v, 2)); this.result = null; this.error = ""; this.$nextTick(() => this.focusExpr()); },
        when(ts) {
          var d = new Date(ts), now = new Date();
          var time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
          return d.toDateString() === now.toDateString() ? time : d.toLocaleDateString([], { day: "numeric", month: "short" }) + ", " + time;
        },

        // ---- tools ----
        num(v) { var n = parseFloat(ascii(v).replace(/,/g, "")); return isFinite(n) ? n : null; },
        pick(name) { this.tool = name; store(TOOL_KEY, name); },
        allTools() { this.tool = null; try { localStorage.removeItem(TOOL_KEY); } catch (e) { /* ignore */ } },
        get toolTitle() { return this.tool ? cfg.i18n.toolNames[this.tool] : ""; },
        get mon() { var m = this.num(this.monKg); return m && m > 0 ? m : 40; },
        get units() { return unitTable(this.mon); },
        unitName(key) { return cfg.i18n.units[key] || key; },
        unitSym(key) { return cfg.i18n.sym[key] || key; },
        setKind(kind) { this.t.convKind = kind; this.t.convFrom = kind === "land" ? "bigha" : "mon"; },
        factor(key) {
          var all = this.units.weight.concat(this.units.land);
          for (var i = 0; i < all.length; i++) if (all[i][0] === key) return all[i][1];
          return 1;
        },
        fmtMoney(v) { return money(v); },
        fmt0(v) { return fmt(Math.round(v), 0); },
        cashLine(d) { var c = this.num(this.t.cash[d]); return c ? c * Number(d) : 0; },
        clearCash() { this.t.cash = {}; },
        get words() { return takaWords(this.num(this.t.wordsAmount)); },
        get rows() {
          var t = this.t, n = this.num.bind(this), L = cfg.i18n.tools, self = this;
          switch (this.tool) {
            case "discount": {
              var p = n(t.price), o = n(t.off);
              if (p === null || o === null) return [];
              var d = p * o / 100;
              return [{ k: L.saved, v: d }, { k: L.payable, v: p - d, main: true }];
            }
            case "vat": {
              var a = n(t.vatAmount), r = n(t.vatRate);
              if (a === null || r === null) return [];
              if (t.vatMode === "add") {
                var tax = a * r / 100;
                return [{ k: L.tax, v: tax }, { k: L.withTax, v: a + tax, main: true }];
              }
              var net = a / (1 + r / 100);
              return [{ k: L.tax, v: a - net }, { k: L.beforeTax, v: net, main: true }];
            }
            case "profit": {
              var c = n(t.cost), s = n(t.sell);
              if (c === null || s === null) return [];
              var pr = s - c;
              var out = [{ k: pr >= 0 ? L.profit : L.loss, v: Math.abs(pr), main: true, tone: pr >= 0 ? "good" : "critical" }];
              if (s) out.push({ k: L.margin, v: pr / s * 100, pct: true });
              if (c) out.push({ k: L.markup, v: pr / c * 100, pct: true });
              return out;
            }
            case "split": {
              var tot = n(t.splitTotal), ppl = n(t.people);
              if (tot === null || !ppl || ppl < 1) return [];
              return [{ k: L.each, v: tot / Math.round(ppl), main: true }];
            }
            case "interest": {
              var P = n(t.principal), R = n(t.rate), M = n(t.months);
              if (P === null || R === null || M === null) return [];
              var I = P * R / 100 * M / 12;
              return [{ k: L.interest, v: I }, { k: L.total, v: P + I, main: true }, { k: L.perMonth, v: M ? (P + I) / M : 0 }];
            }
            case "emi": {
              // Reducing balance, paid monthly — how banks quote a term loan.
              var LR = n(t.emiRate), LN = Math.round(n(t.emiMonths) || 0), fee = n(t.emiFee) || 0;
              if (LR === null || LR < 0 || LN < 1) return [];
              if (t.emiMode === "borrow") {
                var B = n(t.emiBudget);
                if (B === null || B <= 0) return [];
                var can = B / emiOf(1, LR, LN);
                return [{ k: L.canBorrow, v: can, main: true }, { k: L.interest, v: B * LN - can }, { k: L.total, v: B * LN }];
              }
              var LP = n(t.emiAmount);
              if (LP === null || LP <= 0) return [];
              var emi = emiOf(LP, LR, LN), out2 = [{ k: L.emi, v: emi, main: true }, { k: L.interest, v: emi * LN - LP, tone: "critical" }, { k: L.total, v: emi * LN }];
              if (fee) out2.push({ k: L.fee, v: LP * fee / 100 }, { k: L.inHand, v: LP - LP * fee / 100 },
                                 { k: L.realRate, v: rateFor(LP - LP * fee / 100, LN, emi), pct: true, tone: "critical" });
              return out2;
            }
            case "prepay": {
              var PB = n(t.preBalance), PR = n(t.preRate), PN = Math.round(n(t.preMonths) || 0), PX = n(t.preExtra) || 0, PL = n(t.preLump) || 0;
              if (PB === null || PB <= 0 || PR === null || PN < 1 || (!PX && !PL)) return [];
              var pe = emiOf(PB, PR, PN), before = pe * PN - PB;
              if (PL >= PB) return [{ k: L.clearedNow, text: "✓", main: true, tone: "good" }, { k: L.interestSaved, v: before, tone: "good" }];
              var after = payOff(PB - PL, PR, pe + PX);
              if (!after) return [];
              return [
                { k: L.interestSaved, v: Math.max(before - after.interest, 0), main: true, tone: "good" },
                { k: L.doneIn, text: this.monthsText(after.months) },
                { k: L.monthsSaved, text: this.monthsText(Math.max(PN - after.months, 0)), tone: "good" },
                { k: L.emiNow, v: pe },
              ];
            }
            case "flat": {
              // A flat rate charges interest on the whole loan for the whole time — the real (reducing) rate is far higher.
              var FP = n(t.flatAmount), FR = n(t.flatRate), FN = Math.round(n(t.flatMonths) || 0);
              if (FP === null || FP <= 0 || FR === null || FN < 1) return [];
              var fi = FP * FR / 100 * FN / 12, fe = (FP + fi) / FN;
              return [{ k: L.realRate, v: rateFor(FP, FN, fe), pct: true, main: true, tone: "critical" }, { k: L.emi, v: fe }, { k: L.interest, v: fi }, { k: L.total, v: FP + fi }];
            }
            case "fdr": {
              var FA = n(t.fdrAmount), FY = n(t.fdrRate), FM = Math.round(n(t.fdrMonths) || 0), tax = n(t.fdrTax) || 0, charge = n(t.fdrCharge) || 0;
              if (FA === null || FA <= 0 || FY === null || FM < 1) return [];
              if (t.fdrMode === "grow") {
                // Profit added to the deposit every 3 months (most bank FDRs), tax taken from each year's profit.
                var q = Math.floor(FM / 3), rest = FM % 3, grown = FA * Math.pow(1 + FY / 400, q) * (1 + FY / 1200 * rest);
                var gross = grown - FA, taxed = gross * tax / 100, net = gross - taxed - charge;
                return [{ k: L.profit, v: gross, tone: "good" }, { k: L.taxCut, v: taxed }, ...(charge ? [{ k: L.charges, v: charge }] : []),
                        { k: L.netProfit, v: net, tone: net >= 0 ? "good" : "critical" }, { k: L.maturity, v: FA + net, main: true }];
              }
              // Profit paid out (a savings certificate, a monthly-income deposit): every month or every 3 months.
              var every = t.fdrMode === "quarter" ? 3 : 1, each = FA * FY / 1200 * every, eachNet = each * (1 - tax / 100);
              return [{ k: every === 3 ? L.every3 : L.everyMonth, v: eachNet, main: true, tone: "good" }, { k: L.taxCut, v: each - eachNet },
                      { k: L.netProfit, v: eachNet * FM / every - charge, tone: "good" }, { k: L.backAtEnd, v: FA }];
            }
            case "goal": {
              var GT = n(t.goalTarget), GY = n(t.goalYears), GR = n(t.goalRate) || 0, GH = n(t.goalHave) || 0;
              if (GT === null || GT <= 0 || !GY || GY <= 0) return [];
              var gn = Math.round(GY * 12), gr = GR / 1200, haveGrows = GH * Math.pow(1 + gr, gn), need = Math.max(GT - haveGrows, 0);
              if (!need) return [{ k: L.perMonthSave, v: 0, main: true, tone: "good" }, { k: L.haveGrows, v: haveGrows, tone: "good" }];
              var per = gr ? need * gr / ((Math.pow(1 + gr, gn) - 1) * (1 + gr)) : need / gn;
              var rowsG = [{ k: L.perMonthSave, v: per, main: true }, { k: L.deposited, v: per * gn + GH }, { k: L.earned, v: GT - per * gn - GH, tone: "good" }];
              if (GH) rowsG.push({ k: L.haveGrows, v: haveGrows });
              return rowsG;
            }
            case "cardmin": {
              // Only the minimum each month: a share of what's owed, never under the floor — interest on what's left.
              var CB = n(t.minBalance), CR = n(t.minRate), CP = n(t.minPct) || 5, CF = n(t.minFloor) || 0, CX = n(t.minFixed);
              if (CB === null || CB <= 0 || CR === null) return [];
              var mins = payOff(CB, CR, 0, function (b) { return Math.max(b * CP / 100, Math.min(CF, b * (1 + CR / 1200))); });
              if (!mins) return [{ k: L.neverClears, text: "∞", main: true, tone: "critical" }];
              var rowsC = [{ k: L.minOnlyTime, text: this.monthsText(mins.months), main: true, tone: "critical" },
                           { k: L.interest, v: mins.interest, tone: "critical" },
                           { k: L.firstMin, v: Math.max(CB * CP / 100, Math.min(CF, CB)) }];
              if (CX) {
                var fixed = payOff(CB, CR, CX);
                if (fixed) rowsC.push({ k: L.withFixed, text: this.monthsText(fixed.months) }, { k: L.interestSaved, v: Math.max(mins.interest - fixed.interest, 0), tone: "good" });
                else rowsC.push({ k: L.withFixed, text: L.tooLittle, tone: "critical" });
              }
              return rowsC;
            }
            case "cardcash": {
              // Cash from a credit card: a fee (with VAT on it) at once, and interest from that day — no interest-free days.
              var KA = n(t.cashAmount), KF = n(t.cashFee) || 0, KV = n(t.cashVat) || 0, KR = n(t.cashRate), KD = n(t.cashDays) || 0;
              if (KA === null || KA <= 0 || KR === null) return [];
              var kf = KA * KF / 100, kv = kf * KV / 100, ki = KA * KR / 100 * KD / 365, cost = kf + kv + ki;
              var rowsK = [{ k: L.cashCost, v: cost, main: true, tone: "critical" }, { k: L.fee, v: kf }, { k: L.vatOnFee, v: kv }, { k: L.interest, v: ki }];
              if (KD > 0) rowsK.push({ k: L.yearlyCost, v: cost / KA * 365 / KD * 100, pct: true, tone: "critical" });
              return rowsK;
            }
            case "dps": {
              // A deposit at the start of every month, interest added monthly.
              var D = n(t.dpsAmount), DR = n(t.dpsRate), DY = n(t.dpsYears);
              if (D === null || DR === null || !DY || DY <= 0) return [];
              var dn = Math.round(DY * 12), dr = DR / 1200, paid = D * dn;
              var fv = dr ? D * (Math.pow(1 + dr, dn) - 1) / dr * (1 + dr) : paid;
              return [{ k: L.deposited, v: paid }, { k: L.earned, v: fv - paid, tone: "good" }, { k: L.maturity, v: fv, main: true }];
            }
            case "rate": {
              var q = n(t.qty), ur = n(t.unitRate);
              if (q === null || ur === null) return [];
              var kg = q * this.factor(t.qtyUnit), perKg = ur / this.factor(t.rateUnit), mon = this.mon;
              return [
                { k: L.price, v: kg * perKg, main: true },
                { k: L.weight, text: fmt(round(kg, 3)) + " " + this.unitSym("kg") + " = " + fmt(round(kg / mon, 3)) + " " + this.unitSym("mon") },
                { k: L.perKg, v: perKg },
                { k: L.perMon, v: perKg * mon },
              ];
            }
            case "units": {
              var cv = n(t.convValue);
              if (cv === null) return [];
              var base = cv * this.factor(t.convFrom);
              return this.units[t.convKind].filter(function (u) { return u[0] !== t.convFrom; }).map(function (u) {
                return { k: self.unitName(u[0]), v: round(base / u[1], 4), unit: self.unitSym(u[0]) };
              });
            }
            case "cash": {
              var sum = 0, count = 0;
              NOTES.forEach(function (d) { var c = n(t.cash[d]); if (c) { sum += c * Number(d); count += c; } });
              if (!count) return [];
              return [{ k: L.cashTotal, v: sum, main: true }, { k: L.pieces, text: fmt(count) }];
            }
          }
          return [];
        },
        monthsText(m) {
          var L = cfg.i18n.tools, y = Math.floor(m / 12), mo = m % 12, parts = [];
          if (y) parts.push((y === 1 ? L.year1 : L.years).replace("{n}", y));
          if (mo || !y) parts.push((mo === 1 ? L.month1 : L.months).replace("{n}", mo));
          return parts.join(" ");
        },
        // The EMI loan, year by year (or month by month): paid off, interest, still owed.
        get schedule() {
          var t = this.t, n = this.num.bind(this);
          if (this.tool !== "emi" || t.emiMode !== "emi") return [];
          var P = n(t.emiAmount), R = n(t.emiRate), N = Math.round(n(t.emiMonths) || 0);
          if (!P || P <= 0 || R === null || R < 0 || N < 1 || N > 600) return [];
          var emi = emiOf(P, R, N), r = R / 1200, bal = P, out = [], cur = null;
          for (var m = 1; m <= N; m++) {
            var i = bal * r, prin = Math.min(emi - i, bal);
            bal = Math.max(bal - prin, 0);
            var label = t.emiYearly ? Math.ceil(m / 12) : m;
            if (!cur || cur.label !== label) { cur = { label: label, prin: 0, int: 0, bal: 0 }; out.push(cur); }
            cur.prin += prin; cur.int += i; cur.bal = bal;
          }
          return out;
        },
        // Two parts of one whole, for the bar under the answer: [{label, v, tone}].
        get split() {
          var t = this.t, n = this.num.bind(this), L = cfg.i18n.tools, rows = this.rows;
          if (!rows.length) return [];
          function find(k) { for (var i = 0; i < rows.length; i++) if (rows[i].k === k) return rows[i].v; return null; }
          if (this.tool === "emi" && t.emiMode === "emi") return [{ label: L.principal, v: n(t.emiAmount) }, { label: L.interest, v: find(L.interest), tone: "interest" }];
          if (this.tool === "emi") return [{ label: L.principal, v: find(L.canBorrow) }, { label: L.interest, v: find(L.interest), tone: "interest" }];
          if (this.tool === "flat") return [{ label: L.principal, v: n(t.flatAmount) }, { label: L.interest, v: find(L.interest), tone: "interest" }];
          if (this.tool === "cardmin" && find(L.interest) !== null) return [{ label: L.owed, v: n(t.minBalance) }, { label: L.interest, v: find(L.interest), tone: "interest" }];
          if (this.tool === "fdr" && t.fdrMode === "grow") return [{ label: L.yourMoney, v: n(t.fdrAmount) }, { label: L.netProfit, v: Math.max(find(L.netProfit) || 0, 0), tone: "profit" }];
          if (this.tool === "dps" || this.tool === "goal") {
            var dep = find(L.deposited), earn = find(L.earned);
            if (dep !== null && earn !== null) return [{ label: L.deposited, v: dep }, { label: L.earned, v: Math.max(earn, 0), tone: "profit" }];
          }
          return [];
        },
        splitPct(part) {
          var total = this.split.reduce(function (a, p) { return a + (p.v || 0); }, 0);
          return total > 0 ? Math.max((part.v || 0) / total * 100, 0) : 0;
        },
        rowText(r) {
          if (r.text !== undefined) return r.text;
          if (r.unit) return fmt(r.v, 4) + " " + r.unit;
          return r.pct ? fmt(round(r.v, 2), 2) + "%" : money(r.v);
        },
        logTool() {
          var rows = this.rows;
          var main = rows.filter(function (r) { return r.main && r.v !== undefined && !r.pct; })[0] ||
                     rows.filter(function (r) { return r.v !== undefined && !r.pct; })[0];
          if (main) { this.addHistory(cfg.i18n.toolNames[this.tool], round(main.v, 2), main.k); FT.toast(cfg.i18n.saved); }
        },

        // ---- dragging (desktop floating panel) ----
        get panelStyle() {
          if (this.isSheet || !this.pos) return "";
          return "left:" + this.pos.x + "px;top:" + this.pos.y + "px;right:auto;";
        },
        dragStart(e) {
          if (this.isSheet || e.button !== 0 || e.target.closest("button")) return;
          var panel = this.$refs.panel, rect = panel.getBoundingClientRect();
          var dx = e.clientX - rect.left, dy = e.clientY - rect.top, self = this;
          panel.classList.add("is-dragging");
          function move(ev) { self.pos = { x: ev.clientX - dx, y: ev.clientY - dy }; self.clampPos(); }
          function up() {
            panel.classList.remove("is-dragging");
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", up);
            self.savedPos = true;
            try { localStorage.setItem(POS_KEY, JSON.stringify(self.pos)); } catch (err) { /* ignore */ }
          }
          window.addEventListener("pointermove", move);
          window.addEventListener("pointerup", up);
          e.preventDefault();
        },
        // Unless the user parked the panel somewhere, keep it off the field
        // it's about to fill: slide it to the left of that field's form.
        avoidTarget() {
          if (this.isSheet || !this.target || this.savedPos) return;
          this.pos = null;
          var panel = this.$refs.panel.getBoundingClientRect();
          var box = (this.target.closest("form") || this.target).getBoundingClientRect();
          var overlaps = !(box.right < panel.left || box.left > panel.right || box.bottom < panel.top || box.top > panel.bottom);
          if (overlaps && box.left - panel.width - 16 >= 8) this.pos = { x: box.left - panel.width - 16, y: panel.top };
        },
        clampPos() {
          if (!this.pos || !this.$refs.panel) return;
          var w = this.$refs.panel.offsetWidth, h = Math.min(this.$refs.panel.offsetHeight, window.innerHeight - 16);
          this.pos = {
            x: Math.max(8, Math.min(this.pos.x, window.innerWidth - w - 8)),
            y: Math.max(8, Math.min(this.pos.y, window.innerHeight - h - 8)),
          };
        },
        resetPos() { this.pos = null; this.savedPos = false; try { localStorage.removeItem(POS_KEY); } catch (e) { /* ignore */ } },
      };
    });
  });
})();
