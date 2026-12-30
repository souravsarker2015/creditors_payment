/* My highlights (work/highlights.html) and revising them (work/highlights_revise.html):

   - hlList: a thought written beside a highlight, right on the list; and all of them read aloud, one after another,
     with the voices and the speed chosen in the Reader's Aa (speech.js) — for a bus ride, or with your eyes closed;
   - hlRevise: today's few, one at a time (highlights.py: revision). An exam highlight asks its question first.
     Keys: Space shows it, 2 or → "I remember it", 1 or ← "Again tomorrow", 3 "Leave it out", E your thought, L listen, Z undo, Esc back. */
(function () {
  "use strict";
  var d = document, W = window.Work, PREFS = "ft-reader", RATES = [0.8, 1, 1.25, 1.5, 2];
  function data(id) { var el = d.getElementById(id); return el ? JSON.parse(el.textContent) : {}; }
  var X = data("hl-text"), t = function (k) { return X[k] || k; };
  function prefs() { return Object.assign({ rate: 1, voiceBn: "", voiceEn: "" }, W.recall(PREFS, {}) || {}); }
  function setRate(r) { W.store(PREFS, Object.assign({}, W.recall(PREFS, {}) || {}, { rate: r })); }
  function nextRate() { var at = RATES.indexOf(prefs().rate), r = RATES[(at + 1) % RATES.length]; setRate(r); return r; }
  function typing(e) { var el = e.target; return !!(el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))); }
  function failed(r) { W.toast((r && r.error) || t("notSaved"), "warn"); }

  d.addEventListener("alpine:init", function () {
    /* ── the list ── */
    Alpine.data("hlList", function () {
      return {
        state: "off", at: 0, total: 0, rate: prefs().rate, loop: false, canSpeak: !!(window.Speak && Speak.ok),
        rows: function () { return Array.prototype.slice.call(this.$root.querySelectorAll(".whl-row")); },
        said: function () {                 // what's read: where it's from when that changes, the words, your thought
          var group = null, under = null;
          return this.rows().map(function (row) {
            var g = row.closest(".whl-group"), out = "", u = row.getAttribute("data-under") || "";
            if (g !== group) { group = g; under = null; out += g.getAttribute("data-title") + ".\n"; }
            if (u && u !== under) out += u + (/[.?!।]$/.test(u) ? "" : ".") + "\n";
            under = u;
            var note = row.getAttribute("data-note");
            return out + row.querySelector("a").textContent.trim() + (note ? ".\n" + t("thought") + ": " + note : "");
          });
        },
        init: function () {
          var self = this;
          if (!this.canSpeak) return;
          this.player = Speak.player({
            items: function () { return self.said(); }, prefs: prefs,
            at: function (i) {
              self.at = i;
              self.rows().forEach(function (r, n) { r.classList.toggle("is-read", n === i); });
              var r = self.rows()[i], b = r && r.getBoundingClientRect();
              if (b && (b.top < 90 || b.bottom > innerHeight - 150)) r.scrollIntoView({ block: "center", behavior: "smooth" });
            },
            state: function (s) { self.state = s; if (window.Ambient) Ambient.duck(s === "on"); if (s === "off") self.rows().forEach(function (r) { r.classList.remove("is-read"); }); },
            noBangla: function () { W.toast(t("noBangla"), "warn"); },
          });
        },
        listen: function () { if (!this.player) { W.toast(t("noVoice"), "warn"); return; } this.total = this.rows().length; if (this.state === "off") this.player.play(0); else this.player.toggle(); },
        from: function (el) { if (this.player) { this.total = this.rows().length; this.player.play(this.rows().indexOf(el.closest(".whl-row"))); } },
        step: function (by) { this.player.step(by); },
        stop: function () { this.player.stop(); },
        faster: function () { this.rate = nextRate(); if (this.state === "on") this.player.play(); },
        again: function () { this.loop = this.player.loop = !this.loop; },
        think: function (el) {
          var row = el.closest(".whl-row"), g = function (k) { return row.getAttribute("data-" + k) || ""; }, words = row.querySelector("a").textContent.trim();
          W.hl.askThought(words, g("note"), g("hl"), function (note) {
            W.api(X.api, { action: "think", kind: g("kind"), id: g("id"), n: g("n"), words: words, note: note }).then(function (r) {
              if (!r || !(r.ok || r.queued)) return failed(r);
              var now = r.note == null ? note : r.note, p = row.querySelector(".whl-note");
              row.setAttribute("data-note", now); p.querySelector("span").textContent = now; p.hidden = !now;
            });
          });
        },
      };
    });

    /* ── today's few ── */
    Alpine.data("hlRevise", function () {
      var D = data("hl-data");
      return {
        rows: D.rows || [], pos: 0, open: false, said: "", history: [], kept: 0, speaking: false, canSpeak: !!(window.Speak && Speak.ok), swipe: null,
        init: function () { this.draw(); },
        cur: function () { return this.rows[this.pos] || {}; },
        over: function () { return this.pos >= this.rows.length; },
        asks: function () { return !!this.cur().question; },
        draw: function () {
          var self = this, c = this.cur();
          this.hush(); this.open = !c.question;
          this.$nextTick(function () { if (!self.over() && self.$refs.words) { self.$refs.words.innerHTML = W.markdown(c.md); W.enrich && W.enrich(self.$refs.words, {}); } });
        },
        show: function () { this.open = true; },
        send: function (action) { var c = this.cur(); return W.api(D.api, { action: action, kind: c.kind, id: c.id, key: c.key }); },
        look: function (how) {
          if (this.over() || !this.open) return;
          var self = this;
          this.send(how).then(function (r) { if (!r || !(r.ok || r.queued)) return failed(r); if (r.back) self.said = t(how === "got" ? "backOn" : "backSoon").replace("%(day)s", r.back); });
          this.said = ""; this.history.push(how); if (how === "got") this.kept++;
          this.pos++; this.draw();
          if (how === "out") W.toast(t("leftOut"), "", { label: t("undo"), run: function () { self.undo(); } });
        },
        undo: function () {
          if (!this.history.length) return;
          if (this.history.pop() === "got") this.kept--;
          this.pos--; this.said = ""; this.draw(); this.open = true;
          var c = this.cur();
          W.api(D.api, { action: "back", kind: c.kind, id: c.id, key: c.key });
        },
        think: function () {
          var c = this.cur(); if (this.over()) return;
          W.hl.askThought(c.text, c.note, c.color, function (note) {
            W.api(D.api, { action: "think", kind: c.kind, id: c.id, n: c.n, words: c.md, note: note }).then(function (r) {
              if (!r || !(r.ok || r.queued)) return failed(r);
              c.note = r.note == null ? note : r.note;
            });
          });
        },
        listen: function () {
          var self = this, c = this.cur();
          if (!this.canSpeak) { W.toast(t("noVoice"), "warn"); return; }
          if (this.speaking) return this.hush();
          this.player = this.player || Speak.player({ items: function () { return self.open ? [self.cur().text, self.cur().note].filter(Boolean) : [self.cur().question]; }, prefs: prefs,
            state: function (s) { self.speaking = s === "on"; }, noBangla: function () { W.toast(t("noBangla"), "warn"); } });
          if (c.text) this.player.play(0);
        },
        hush: function () { if (this.player && this.player.state !== "off") this.player.stop(); },
        down: function (e) { if (this.open && e.pointerType !== "mouse") this.swipe = { x: e.clientX, y: e.clientY, dx: 0 }; },
        move: function (e) { var s = this.swipe; if (!s) return; s.dx = e.clientX - s.x; if (Math.abs(e.clientY - s.y) > Math.abs(s.dx) + 10) this.swipe = null; },
        up: function () { var s = this.swipe; this.swipe = null; if (s && Math.abs(s.dx) > 90) this.look(s.dx > 0 ? "got" : "again"); },
        swipeStyle: function () { return this.swipe ? "transform: translateX(" + this.swipe.dx + "px) rotate(" + this.swipe.dx / 30 + "deg)" : ""; },
        key: function (e) {
          if (typing(e) || e.ctrlKey || e.metaKey || e.altKey || e.ftOverlay || d.querySelector("dialog[open]")) return;
          var k = e.key.toLowerCase();
          if (k === "?") { e.preventDefault(); d.dispatchEvent(new CustomEvent("work:help")); return; }
          if (k === "escape") { location.href = D.back; return; }
          if (k === "z") { e.preventDefault(); this.undo(); return; }
          if (this.over()) return;
          if (k === " " || k === "enter") { if (e.target.closest && e.target.closest("button, a")) return; e.preventDefault(); if (!this.open) this.show(); else this.look("got"); }
          else if (k === "2" || k === "arrowright") { e.preventDefault(); if (this.open) this.look("got"); else this.show(); }
          else if (k === "1" || k === "arrowleft") { e.preventDefault(); this.look("again"); }
          else if (k === "3") { e.preventDefault(); this.look("out"); }
          else if (k === "e") { e.preventDefault(); this.think(); }
          else if (k === "l") { e.preventDefault(); this.listen(); }
        },
      };
    });
  });
})();
