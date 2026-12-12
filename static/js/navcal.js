/* The calendar in the top bar (templates/partials/nav_calendar.html): a month to look at, with the Bangla date
   under each day, the fixed holidays, the Hijri date, "in 45 days", a day counter and "30 days after".
   Works in the browser only — nothing is saved or sent. The month grid is flatpickr (already on every page);
   the panel is a <dialog popover>, so it always sits above the page and closes on Esc or a tap outside. */
(function () {
  "use strict";
  var DAY = 864e5;

  /* The Bangla calendar (Bangladesh, 2019 revision): every Bangla date falls on the same English date each year.
     Matches apps/business/calendar/bangla.py; the farm calendar (calendar.js) uses this one too. */
  var STARTS = [[4, 14], [5, 15], [6, 15], [7, 16], [8, 16], [9, 16], [10, 17], [11, 16], [12, 16], [1, 15], [2, 14], [3, 15]];
  function starts(y) { var g = y + 593; return STARTS.map(function (md, i) { return Date.UTC(i < 9 ? g : g + 1, md[0] - 1, md[1]); }); }
  function toBangla(ms) {   // ms: midnight UTC of the English date
    var d = new Date(ms), y = d.getUTCFullYear(), m = d.getUTCMonth() + 1, dd = d.getUTCDate();
    var by = (m > 4 || (m === 4 && dd >= 14)) ? y - 593 : y - 594;
    var s = starts(by), i = 11;
    while (s[i] > ms) i--;
    return { y: by, m: i + 1, d: Math.round((ms - s[i]) / DAY) + 1 };
  }
  function monthLength(y, m) { var s = starts(y), end = m < 12 ? s[m] : starts(y + 1)[0]; return Math.round((end - s[m - 1]) / DAY); }
  window.FTBangla = { starts: starts, toBangla: toBangla, monthLength: monthLength };

  /* Old browsers without the popover attribute get the small polyfill, and only they download it. */
  if (!Object.prototype.hasOwnProperty.call(HTMLElement.prototype, "popover")) {
    var s = document.createElement("script");
    s.src = "https://cdn.jsdelivr.net/npm/@oddbird/popover-polyfill@0.7.3/dist/popover.iife.min.js";
    document.head.appendChild(s);
  }

  function utc(d) { return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()); }
  function midnight(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
  function addDays(d, n) { return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n); }
  function between(a, b) { return Math.round((utc(b) - utc(a)) / DAY); }

  /* The date on the button: today's day of the month, kept right past midnight. */
  function stampToday() {
    var n = String(new Date().getDate());
    document.querySelectorAll("[data-ncal-day]").forEach(function (el) { if (el.textContent !== n) el.textContent = n; });
  }
  document.addEventListener("DOMContentLoaded", stampToday);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) stampToday(); });
  setInterval(stampToday, 60000);

  var opener = null;   // the button it was opened from: on a computer the panel opens right under it
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest('[popovertarget="ncal"]');
    if (b && !b.closest("#ncal")) opener = b;
  }, true);

  document.addEventListener("keydown", function (e) {   // Alt+K opens and closes it from any page
    if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.code !== "KeyK") return;
    var p = document.getElementById("ncal");
    if (!p || !p.togglePopover) return;
    e.preventDefault();
    p.togglePopover();
  });

  document.addEventListener("alpine:init", function () {
    Alpine.data("navCal", function (cfg) {
      var T = cfg.i18n, bn = cfg.lang === "bn", loc = bn ? "bn-BD" : "en-GB";
      var fp = null;   // flatpickr, kept out of Alpine's reach (a proxied instance breaks it)
      function num(n) { return Number(n).toLocaleString(loc, { useGrouping: false }); }
      function fill(s, o) { return String(s).replace(/\{(\w+)\}/g, function (_, k) { return o[k]; }); }
      function count(n, one, many) { return fill(n === 1 ? one : many, { n: num(n) }); }
      function holidaysOn(d) {
        var out = [], m = d.getMonth() + 1, dd = d.getDate(), b = toBangla(utc(d));
        cfg.national.forEach(function (h) { if (h[0] === m && h[1] === dd) out.push(h[2]); });
        cfg.bangla.forEach(function (h) { if (h[0] === b.m && h[1] === b.d) out.push(h[2]); });
        return out;
      }
      function monthsAndDays(a, b) {   // a <= b: whole months, then the days left over
        var m = (b.getFullYear() - a.getFullYear()) * 12 + b.getMonth() - a.getMonth();
        function step(k) { var x = new Date(a.getFullYear(), a.getMonth() + k, 1); x.setDate(Math.min(a.getDate(), new Date(x.getFullYear(), x.getMonth() + 1, 0).getDate())); return x; }
        if (step(m) > b) m--;
        return { m: m, d: between(step(m), b) };
      }

      return {
        today: midnight(new Date()), sel: midnight(new Date()), mode: "day", range: [],
        addN: 30, dir: 1, showBn: true,

        init() {
          try { this.showBn = localStorage.getItem("ft-ncal-bn") !== "0"; } catch (e) { /* storage off */ }
        },
        // opened: the calendar is built the first time, and always starts on today
        onToggle(e) {
          if (e.newState !== "open") return;
          this.today = midnight(new Date());
          if (!fp) this.build();
          this.goToday();
          this.place();
        },
        // computers: under the button it came from (or the top bar's, for Alt+K), kept on the screen. Phones: the CSS sheet.
        place() {
          var el = this.$root, b = opener && opener.isConnected && opener.getClientRects().length ? opener : document.querySelector(".topbar .ncal-trigger");
          el.style.top = el.style.right = el.style.maxHeight = "";
          if (matchMedia("(max-width: 639.98px)").matches || !b || !b.getClientRects().length) return;
          var r = b.getBoundingClientRect(), w = el.offsetWidth;
          el.style.right = Math.max(12, Math.min(innerWidth - r.right, innerWidth - w - 12)) + "px";
          el.style.top = (r.bottom + 8) + "px";
          el.style.maxHeight = (innerHeight - r.bottom - 20) + "px";
        },
        build() {
          var self = this;
          fp = flatpickr(this.$refs.cal.firstElementChild, {
            inline: true, disableMobile: true, monthSelectorType: "static",
            locale: bn && flatpickr.l10ns.bn ? "bn" : "default",
            onDayCreate: function (_, __, ___, el) { self.decorate(el); },
            onChange: function (dates) { self.picked(dates); },
          });
        },
        // each day: its Bangla date underneath, a dot on a holiday, Friday and Saturday shaded
        decorate(el) {
          var d = el.dateObj, b = toBangla(utc(d)), hol = holidaysOn(d), wd = d.getDay();
          if (wd === 5 || wd === 6) el.classList.add("is-weekend");
          if (hol.length) { el.classList.add("is-holiday"); el.title = hol.join(" · "); }
          if (this.showBn) {
            var s = document.createElement("small");
            s.className = "ncal-bn" + (b.d === 1 ? " is-first" : "");
            s.textContent = b.d === 1 ? cfg.months[b.m - 1] : (bn ? num(b.d) : b.d);
            el.appendChild(s);
          }
          el.setAttribute("aria-label", this.longDate(d) + (this.showBn ? " · " + this.banglaDate(d) : "") + (hol.length ? " · " + hol.join(", ") : ""));
        },
        picked(dates) {
          if (this.mode === "day") { if (dates[0]) this.sel = midnight(dates[0]); }
          else this.range = dates.map(midnight);
        },
        setMode(m) {
          if (this.mode === m) return;
          this.mode = m; this.range = [];
          fp.set("mode", m === "count" ? "range" : "single");
          if (m === "day") fp.setDate(this.sel, false); else fp.clear();
          this.focusDay();
        },
        goToday() {
          this.today = midnight(new Date());
          if (this.mode === "count") { this.mode = "day"; fp.set("mode", "single"); this.range = []; }
          this.sel = this.today;
          fp.setDate(this.today, false);
          fp.jumpToDate(this.today);
          this.focusDay();
        },
        show(d) {   // jump to a date the panel worked out ("30 days after" → that day)
          if (this.mode !== "day") this.setMode("day");
          this.sel = d; fp.setDate(d, false); fp.jumpToDate(d); this.focusDay();
        },
        focusDay() {
          var cal = this.$refs.cal;
          requestAnimationFrame(function () {
            var day = cal.querySelector(".flatpickr-day.selected, .flatpickr-day.today");
            if (day) day.focus({ preventScroll: true });
          });
        },
        toggleBn() {
          this.showBn = !this.showBn;
          try { localStorage.setItem("ft-ncal-bn", this.showBn ? "1" : "0"); } catch (e) { /* storage off */ }
          if (fp) fp.redraw();
        },

        // ── words ──
        longDate(d) { return d.toLocaleDateString(loc, { weekday: "long", day: "numeric", month: "long", year: "numeric" }); },
        shortDate(d) { return d.toLocaleDateString(loc, { weekday: "short", day: "numeric", month: "short", year: "numeric" }); },
        banglaDate(d) { var b = toBangla(utc(d)); return (bn ? num(b.d) : b.d) + " " + cfg.months[b.m - 1] + " " + (bn ? num(b.y) : b.y); },
        // the Saudi (Umm al-Qura) count, a day back: the moon is usually seen in Bangladesh a day later
        hijriDate(d) {
          try {
            var parts = new Intl.DateTimeFormat(loc + "-u-ca-islamic-umalqura", { day: "numeric", month: "long", year: "numeric" }).formatToParts(addDays(d, -1));
            var p = {}; parts.forEach(function (x) { p[x.type] = x.value; });
            return p.day + " " + p.month + " " + p.year;
          } catch (e) { return ""; }
        },
        span(n) {   // 45 → "45 days" / 6 weeks 3 days for the longer ones
          return count(n, T.day1, T.days);
        },
        weeks(n) {
          var w = Math.floor(n / 7), d = n % 7;
          return count(w, T.week1, T.weeks) + (d ? " " + count(d, T.day1, T.days) : "");
        },
        months(a, b) {
          var md = monthsAndDays(a, b);
          return md.m < 1 ? "" : count(md.m, T.month1, T.months) + (md.d ? " " + count(md.d, T.day1, T.days) : "");
        },
        holidays(d) { return holidaysOn(d); },
        isWeekend(d) { var w = d.getDay(); return w === 5 || w === 6; },
        get relative() {
          var n = between(this.today, this.sel);
          if (n === 0) return T.today;
          if (n === 1) return T.tomorrow;
          if (n === -1) return T.yesterday;
          return fill(n > 0 ? T.inN : T.agoN, { n: this.span(Math.abs(n)) });
        },
        get relativeMore() {   // "6 weeks 3 days" / "2 months 5 days" under a far-off date
          var n = Math.abs(between(this.today, this.sel));
          if (n < 14) return "";
          var a = this.sel < this.today ? this.sel : this.today, b = this.sel < this.today ? this.today : this.sel;
          return n >= 60 ? this.months(a, b) : this.weeks(n);
        },
        get added() { return addDays(this.sel, this.dir * (parseInt(this.addN, 10) || 0)); },
        get counted() {
          if (this.range.length < 2) return null;
          var a = this.range[0], b = this.range[1], n = between(a, b);
          return { n: n, a: a, b: b, weeks: n >= 7 ? this.weeks(n) : "", months: n >= 28 ? this.months(a, b) : "", both: n + 1 };
        },
        num: num, fill: fill,
      };
    });
  });
})();
