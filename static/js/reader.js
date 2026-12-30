/* The Reader (work/read.html): notes or exam notes read as a book, one chapter at a time — made for people who'd
   rather not read, after Kindle, Apple Books, Medium, Blinkist and Duolingo:

   - small, finishable steps: a chapter, its minutes ("≈ 4 min"), the minutes left, a bar that fills;
   - no searching for your place: where you stopped is kept to the line (on the server, so on every device);
   - easy on the eyes: size, font (book, clean, easy), line spacing, width, Paper / Sepia / Dark / Night (this device);
   - help to stay on the line: Focus line (only the part you're on is bright), Bold word starts;
   - listening instead: the chapter read aloud part by part, the part marked, on into the next chapter — Bangla
     parts by a Bangla voice, English by an English one (speech.js), chosen in Aa;
   - a reward: a chapter's end is a small celebration, a daily goal (10 min) and its streak;
   - remembering: one line of your own at the end of each chapter, and (exam notes) a test of just that chapter —
     or "Quiz me as I read": each answer hidden until you've thought of it (recalling beats rereading);
   - a chapter's sections (its headings; an exam chapter's sections or questions): listed at its start ("In this
     chapter", what's coming and how long), in the contents, ticked on the bar as you pass them, [ ] to step;
   - a book's parts: the categories inside a note category, each a group of chapters;
   - highlighting (work.js: choose words, or the pen — tap a sentence): kept in the note, or in the answer the words are
     in; all of the book's highlights are a tab of the contents.

   Time read is counted only while the page is in sight and you're reading (scrolling, keys, a tap in the last
   minute — or listening), and sent every 30 s (and on leaving). Keys: ← → chapters, T contents, A text, L listen,
   F focus line (↑ ↓ move it), H highlighter pen, + − size, Esc closes. */
(function () {
  "use strict";
  var d = document, W = window.Work;
  function json(id) { try { return JSON.parse(d.getElementById(id).textContent); } catch (e) { return {}; } }
  var TX = json("read-text");
  function T(k) { return TX[k] || k; }
  var PREFS = "ft-reader", DEFAULT = { size: 19, font: "serif", lh: 1.75, width: 68, theme: "paper", focus: false, bionic: false, rate: 1, quiz: false, voiceBn: "", voiceEn: "" };
  function loadPrefs() { var p = W.recall(PREFS, {}) || {}; return Object.assign({}, DEFAULT, p); }
  function typing(e) { var el = e.target; return !!(el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))); }
  function csrf() { var m = d.cookie.match(/csrftoken=([^;]+)/); return m ? decodeURIComponent(m[1]) : ((d.querySelector("[name=csrfmiddlewaretoken]") || {}).value || ""); }
  var BLOCKS = "p, li, h1, h2, h3, h4, h5, h6, blockquote, pre, table, .wn-code";

  document.addEventListener("alpine:init", function () {
    Alpine.data("reader", function (data) {
      var start = Math.max(0, data.chapters.findIndex(function (c) { return c.key === data.start; }));
      return {
        data: data, chapters: data.chapters, progress: data.progress || {}, stats: data.stats || {}, prefs: loadPrefs(),
        idx: start, pos: 0, resumeAt: 0, toc: false, aa: false, snd: false, goalOpen: false, barHidden: false, justDone: false,
        takeaway: "", kept: false, speaking: false, listenPaused: false, at: -1, voices: [], voicesBn: [], voicesEn: [], warnedBn: false,
        pending: 0, lastActive: Date.now(), T: T, sec: -1, secMarks: [], secEls: [], tocOpen: {}, allSecs: false,
        tab: "toc", hls: [], hlColor: "", hlTotal: 0, marksOn: false, markAt: 0,

        init: function () {
          var self = this;
          d.documentElement.setAttribute("data-reader", "");          // the app's menus step aside (as focus writing)
          this.open(this.idx, true);
          this.countMarks();
          if (data.at) this.$nextTick(function () { self.toMark({ ci: self.idx, id: data.at.id, n: data.at.n }); });      // a link to one highlight
          this.$watch("toc", function (on) { if (on && self.tab === "hl") self.listMarks(); });
          this.watchScroll();
          this.countTime();
          this.keys();
          this.sortable();
          var self2 = this, sized = 0;
          window.addEventListener("resize", function () { clearTimeout(sized); sized = setTimeout(function () { self2.layout(); self2.measure(); }, 200); });
          this.$refs.text.addEventListener("click", function (e) {         // Quiz me: a tap shows the answer
            var a = e.target.closest(".rd-ans");
            if (!a || a.classList.contains("is-shown") || !self2.prefs.quiz) return;
            e.preventDefault(); e.stopPropagation(); a.classList.add("is-shown"); self2.active();
          }, true);
          this.$watch("speaking", function (on) { if (window.Ambient) Ambient.duck(on); if (window.Speak) Speak.awake(on); });     // the background sound steps back while it's read aloud
          if (window.Speak) {                                                 // the voices (speech.js): Bangla and English
            var load = function () { self.voicesBn = Speak.choices("bn"); self.voicesEn = Speak.choices("en"); self.voices = self.voicesBn.concat(self.voicesEn); };
            load(); Speak.onChange(load);
          }
        },

        /* ── the chapter on the page ── */
        cur: function () { return this.chapters[this.idx] || { key: "", title: "", md: "", minutes: 1 }; },
        next: function () { return this.chapters[this.idx + 1]; },
        prog: function (key) { return this.progress[key] || {}; },
        doneCount: function () { var self = this; return this.chapters.filter(function (c) { return self.prog(c.key).done; }).length; },
        allRead: function () { return this.doneCount() === this.chapters.length; },
        chapterOf: function () { return T("chapterOf").replace("%(n)s", this.idx + 1).replace("%(total)s", this.chapters.length); },
        minLeftText: function () { return T("minLeft").replace("%(n)s", Math.max(1, Math.ceil(this.cur().minutes * (1 - this.pos)))); },
        bookMinutesLeft: function () {
          var self = this;
          return this.chapters.reduce(function (s, c) { var p = self.prog(c.key); return s + (p.done ? 0 : Math.ceil(c.minutes * (1 - (p.position || 0)))); }, 0);
        },
        go: function (i) {
          if (i < 0 || i >= this.chapters.length || i === this.idx) return;
          this.flush(); this.stopSpeaking(); var wasListening = this.listenPaused === "next";
          this.open(i, false);
          if (wasListening) this.listen();
        },
        open: function (i, first) {
          var self = this, c = this.chapters[i], el = this.$refs.text;
          this.idx = i; this.justDone = false; this.kept = false; this.openedAt = Date.now(); clearTimeout(this.doneTimer);
          this.sec = -1; this.allSecs = false; this.secMarks = []; this.secEls = [];
          this.takeaway = this.prog(c.key).takeaway || "";
          this.speakList = null;
          this.paint(c, el);
          var u = new URL(location.href); u.searchParams.set("ch", c.key); u.searchParams.delete("hl"); u.searchParams.delete("q"); history.replaceState(null, "", u);
          var p = this.prog(c.key);
          this.resumeAt = p.done ? 0 : (p.position || 0);
          window.scrollTo({ top: 0, behavior: "instant" });
          this.$nextTick(function () {
            self.layout();
            if (first && self.resumeAt > 0.03) self.jump(self.resumeAt);      // opened again: straight back to the line
            self.measure(); self.markFocus();
            setTimeout(function () { self.layout(); self.measure(); }, 600);     // (pictures and diagrams take a moment)
          });
        },
        /* the chapter drawn: a note is one text; an exam chapter its questions, each answer a box of its own — so words
           highlighted in it go into that answer, and "Quiz me" hides all of it, headings and all */
        paint: function (c, el) {
          var self = this;
          el.innerHTML = ""; W.highlightable(el, "", null);
          if (!c.answers) {
            this.part(el, c.md || "", { c: c, kind: "note", id: c.note || c.key, line: c.line }, function (md) { c.md = md; }, c.title);
          } else {
            var lines = (c.md || "").split("\n"), at = 0;
            var between = function (to) {
              var bit = lines.slice(at, to).join("\n"); if (!bit.trim()) return;
              var tmp = d.createElement("div"); tmp.innerHTML = W.markdown(bit);
              while (tmp.firstChild) el.appendChild(tmp.firstChild);
            };
            c.answers.forEach(function (a) {
              between(a.from); at = a.to;
              var box = d.createElement("div"), md = lines.slice(a.from, a.to).join("\n");
              box.className = "rd-ans"; box.setAttribute("data-hint", T("tapAnswer")); box.setAttribute("data-q", a.id);
              el.appendChild(box);
              self.part(box, md, { c: c, kind: "exam", id: a.id, line: a.line }, a.id ? function (now) {
                var all = c.md.split("\n"); c.md = all.slice(0, a.from).concat(now.split("\n"), all.slice(a.to)).join("\n");       // (as many lines: a highlight never adds one)
              } : null, a.q);
            });
            between(lines.length);
          }
          this.dress(el);
        },
        dress: function (el) {
          if (W.enrich) try { W.enrich(el, { note: this.data.kind === "exam" ? "" : this.cur().note }); } catch (e) { /* diagrams etc. */ }
          this.paintCode(el);
          if (this.prefs.bionic) this.bionic(true, el);
        },
        part: function (box, md, where, keep, title) {
          var self = this, now = md;
          var draw = function (text) { var tmp = d.createElement("div"); tmp.innerHTML = W.markdown(text); return tmp; };
          var made = draw(md), was = Array.prototype.map.call(made.children, function (x) { return x.outerHTML; });
          while (made.firstChild) box.appendChild(made.firstChild);
          if (!keep) return;
          W.highlightable(box, md, function (next) {
            var before = now; now = next; keep(next);
            if (where.c === self.cur() && box.isConnected) {
              // only the paragraphs that changed are drawn anew: your place stays, pictures and diagrams don't blink
              var fresh = draw(next), html = Array.prototype.map.call(fresh.children, function (x) { return x.outerHTML; }), kids = Array.prototype.slice.call(box.children);
              if (html.length === was.length && kids.length === was.length) Array.prototype.slice.call(fresh.children).forEach(function (x, i) {
                if (html[i] === was[i]) return;
                var hold = d.createElement("div"); hold.appendChild(x); self.dress(hold); kids[i].replaceWith(x);
              }); else { box.innerHTML = ""; while (fresh.firstChild) box.appendChild(fresh.firstChild); self.dress(box); }
              was = html;
              if (self.speaking) self.speakList = self.spoken();
              self.layout(); self.measure(); self.markFocus();
            }
            self.countMarks(); if (self.toc && self.tab === "hl") self.listMarks();
            self.keepMark(where, before, next);
          }, title);
        },
        // one after another: each is told what the text was before it
        keepMark: function (where, was, now) {
          var self = this;
          this.active();
          this.marking = (this.marking || Promise.resolve()).then(function () {
            return W.api(self.data.mark, { kind: where.kind, id: where.id, line: where.line == null ? "" : where.line, was: was, now: now });
          }).then(function (r) {
            if (r && (r.ok || r.queued)) return;
            W.toast((r && r.error) || T("notSaved"), "warn", r && r.gone ? { label: T("openAgain"), run: function () { location.reload(); } } : undefined);
          });
        },

        /* ── the book's highlights: a tab of the contents ── */
        texts: function (c) {              // the parts of a chapter that can be highlighted: [{id, md}]
          if (!c.answers) return [{ id: 0, md: c.md || "" }];
          var lines = c.md.split("\n");
          return c.answers.filter(function (a) { return a.id; }).map(function (a) { return { id: a.id, md: lines.slice(a.from, a.to).join("\n"), q: a.q }; });
        },
        countMarks: function () {
          var self = this;
          this.hlTotal = this.chapters.reduce(function (n, c) {
            return n + ((c.md || "").indexOf("==") < 0 ? 0 : self.texts(c).reduce(function (k, x) { return k + W.hl.spans(x.md).length; }, 0));
          }, 0);
        },
        listMarks: function () {
          var self = this, out = [], tmp = d.createElement("div");
          this.chapters.forEach(function (c, ci) {
            if ((c.md || "").indexOf("==") < 0) return;
            self.texts(c).forEach(function (x) {
              W.hl.spans(x.md).forEach(function (h, n) {
                tmp.innerHTML = W.markdown(x.md.slice(h.inS, h.inE));
                tmp.querySelectorAll(".katex-html").forEach(function (k) { k.remove(); });
                out.push({ ci: ci, id: x.id, n: n, color: h.color, text: tmp.textContent.trim(), note: h.note, under: x.q || c.title });
              });
            });
          });
          this.hls = out;
        },
        shownMarks: function () { var c = this.hlColor; return this.hls.filter(function (h) { return !c || h.color === c; }); },
        markColors: function () { var on = {}; this.hls.forEach(function (h) { on[h.color] = (on[h.color] || 0) + 1; }); return W.hl.colors.filter(function (c) { return on[c]; }).map(function (c) { return { c: c, n: on[c] }; }); },
        copyMarks: function () {
          var last = "", text = this.shownMarks().map(function (h) { var head = h.under !== last ? (last ? "\n" : "") + h.under + "\n" : ""; last = h.under; return head + "- " + h.text + (h.note ? "\n  💭 " + h.note : ""); }).join("\n");
          var done = function () { W.toast(T("copiedAll")); };
          if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, function () { FT.showText(text); }); else FT.showText(text);
        },
        listenMarks: function () {          // the highlights listed, read aloud one after another (Speak.player)
          var self = this;
          if (!window.Speak || !Speak.ok) { W.toast(T("noVoice"), "warn"); return; }
          if (this.speaking) this.stopSpeaking(); this.listenPaused = false;
          this.markPlayer = this.markPlayer || Speak.player({
            items: function () { return self.shownMarks().map(function (h) { return h.text + (h.note ? ".\n" + h.note : ""); }); },
            prefs: function () { return self.prefs; },
            at: function (i) { self.markAt = i; self.active(); self.$nextTick(function () { var b = self.$root.querySelector(".rd-hls-list .is-read"); if (b) b.scrollIntoView({ block: "nearest" }); }); },
            state: function (s) { self.marksOn = s === "on"; if (window.Ambient) Ambient.duck(s === "on"); },
            noBangla: function () { W.toast(T("noBangla"), "warn"); },
          });
          if (this.markPlayer.state === "off") this.markPlayer.play(0); else this.markPlayer.toggle();
        },
        toMark: function (h) {
          var self = this;
          this.toc = false;
          if (h.ci !== this.idx) { this.go(h.ci); setTimeout(function () { self.toMark(h); }, 80); return; }
          var box = h.id ? this.$refs.text.querySelector('.rd-ans[data-q="' + h.id + '"]') : this.$refs.text;
          if (!box) return;
          if (h.id) box.classList.add("is-shown");
          var m = Array.prototype.filter.call(box.querySelectorAll("mark"), function (x) { return !x.closest("pre, .wn-embed"); })[h.n]; if (!m) return;
          this.resumeAt = 0;
          var r = m.getBoundingClientRect();
          window.scrollTo({ top: Math.max(0, window.scrollY + r.top - innerHeight * 0.35), behavior: "instant" });
          m.classList.add("is-found"); setTimeout(function () { m.classList.remove("is-found"); }, 2200);
        },

        /* code blocks get their colours as they come near (a long chapter's 40 blocks all at once froze the page) */
        paintCode: function (el) {
          if (!window.hljs) return;
          var list = el.querySelectorAll("pre code:not(.language-mermaid):not([data-highlighted])");
          var go = function (x) { try { hljs.highlightElement(x); } catch (e) { /* ok */ } };
          if (!("IntersectionObserver" in window)) { list.forEach(go); return; }
          if (this.codeSeen && el === this.$refs.text) this.codeSeen.disconnect();
          var io = this.codeSeen = new IntersectionObserver(function (es) {
            es.forEach(function (e) { if (e.isIntersecting) { io.unobserve(e.target); go(e.target); } });
          }, { rootMargin: "800px 0px" });
          list.forEach(function (x) { io.observe(x); });
        },
        jump: function (frac) {
          var r = this.$refs.text.getBoundingClientRect(), top = window.scrollY + r.top;
          window.scrollTo({ top: Math.max(0, top + frac * r.height - innerHeight * 0.35), behavior: "smooth" });
          this.resumeAt = 0;
        },

        /* ── how far: the bar, where you stopped, done at the end ── */
        measure: function () {
          var r = this.$refs.text.getBoundingClientRect(), h = Math.max(1, r.height);
          var seen = innerHeight * 0.6 - r.top;
          this.pos = Math.max(0, Math.min(1, seen / h));
          var line = innerHeight * 0.4, at = -1;                     // the section you're in: the last one begun above the reading line
          this.secEls.forEach(function (el, j) { if (el && el.getBoundingClientRect().top <= line) at = j; });
          this.sec = at;
        },

        /* ── sections: a chapter's headings (server: reading.sections) found on the page, and where each starts ── */
        layout: function () {
          var el = this.$refs.text, c = this.cur();
          var heads = {};
          this.secEls = (c.sections || []).map(function (s) {           // (an answer's own headings aren't sections)
            heads[s.level] = heads[s.level] || Array.prototype.filter.call(el.querySelectorAll("h" + s.level), function (h) { return !h.closest(".rd-ans, .wn-embed"); });
            return heads[s.level][s.n] || null;
          });
          var r = el.getBoundingClientRect(), h = Math.max(1, r.height);
          this.secMarks = this.secEls.length > 1 ? this.secEls.map(function (x) { return x ? Math.max(0, Math.min(1, (x.getBoundingClientRect().top - r.top) / h)) : 0; }) : [];
        },
        toSection: function (ci, j) {
          var self = this;
          if (ci !== this.idx) { this.go(ci); setTimeout(function () { self.toSection(ci, j); }, 80); return; }
          var el = this.secEls[j]; if (!el) return;
          window.scrollTo({ top: Math.max(0, window.scrollY + el.getBoundingClientRect().top - 76), behavior: "smooth" });
          this.resumeAt = 0; this.heading = { j: j, at: Date.now() };
        },
        stepSection: function (dir) {           // ] the next section (after the last: the next chapter), [ back
          var n = this.secEls.length, h = this.heading, at = h && Date.now() - h.at < 1000 ? h.j : this.sec;      // (pressed again while still scrolling: on from there)
          if (dir > 0) { if (at + 1 < n) this.toSection(this.idx, at + 1); else this.go(this.idx + 1); return; }
          var el = this.secEls[at];
          if (at === this.sec && el && el.getBoundingClientRect().top < -40) this.toSection(this.idx, at);          // back to this one's start first
          else if (at > 0) this.toSection(this.idx, at - 1);
          else window.scrollTo({ top: 0, behavior: "smooth" });
        },
        secText: function () {
          var s = (this.cur().sections || [])[this.sec];
          return s && this.secEls.length > 1 ? "§ " + (this.sec + 1) + "/" + this.secEls.length + " " + s.title : "";
        },
        whereText: function () { var s = this.secText(); return this.chapterOf() + (s ? " · " + s : "") + " · " + this.minLeftText(); },
        partStart: function (i) { var c = this.chapters[i]; return !!(c && c.part) && (i === 0 || this.chapters[i - 1].part !== c.part); },

        /* Quiz me as I read (exam notes): every answer hidden until it's tapped (.is-quiz) */
        hideAnswers: function () { this.$refs.text.querySelectorAll(".rd-ans.is-shown").forEach(function (a) { a.classList.remove("is-shown"); }); },
        watchScroll: function () {
          var self = this, lastY = window.scrollY, timer = 0;
          window.addEventListener("scroll", function () {
            var y = window.scrollY;
            self.barHidden = y > lastY + 4 && y > 120 && !self.toc && !self.aa && !self.snd;       // reading down: the bar steps aside; up: it's back
            if (y < lastY - 4) self.barHidden = false;
            lastY = y;
            self.measure(); self.markFocus(); self.active();
            clearTimeout(timer); timer = setTimeout(function () { self.save({ position: self.pos }); }, 1200);
          }, { passive: true });
          // the end in sight = read — but not before a quick skim's worth of time (600 words a minute), so a chapter
          // opened and jumped through isn't ticked off
          var check = function () {
            var r = self.$refs.end.getBoundingClientRect();
            if (r.top > innerHeight - 40 || r.bottom < 0) return;
            var wait = Math.min(20000, Math.max(3000, self.cur().words * 100)) - (Date.now() - self.openedAt);
            if (wait > 0) { clearTimeout(self.doneTimer); self.doneTimer = setTimeout(check, wait); return; }
            self.finished();
          };
          new IntersectionObserver(function (es) { es.forEach(function (e) { if (e.isIntersecting) check(); }); }, { threshold: 0.35 }).observe(this.$refs.end);
        },
        finished: function () {
          var c = this.cur(), p = this.prog(c.key);
          if (p.done) return;
          this.progress[c.key] = Object.assign({}, p, { done: true, position: 1 });
          this.justDone = true;
          if (W.cfg.sound) W.play("marimba");          // a small reward (sounds on in the timer's settings)
          this.save({ done: "1", position: 1 });
          if (this.allRead()) W.toast("🎉 " + T("allDone"), "good");
        },
        keepTakeaway: function () {
          var c = this.cur(), was = this.prog(c.key).takeaway || "";
          if (this.takeaway.trim() === was.trim()) return;
          this.progress[c.key] = Object.assign({}, this.prog(c.key), { takeaway: this.takeaway.trim() });
          this.save({ takeaway: this.takeaway.trim() }); this.kept = true;
        },

        /* ── time read: only while reading ── */
        active: function () { this.lastActive = Date.now(); },
        countTime: function () {
          var self = this, wasMet = !!this.stats.reached;
          ["keydown", "pointerdown", "wheel", "touchstart"].forEach(function (t) { d.addEventListener(t, function () { self.active(); }, { passive: true }); });
          setInterval(function () {
            if (!d.hidden && (self.speaking || self.marksOn || Date.now() - self.lastActive < 60000)) self.pending++;
            if (!wasMet && self.stats.goal && self.todayMin() >= self.stats.goal) { wasMet = true; self.stats.reached = true; W.toast("🎯 " + T("goalMet"), "good"); }
          }, 1000);
          setInterval(function () { if (self.pending >= 30) self.flush(); }, 5000);
          d.addEventListener("visibilitychange", function () { if (d.hidden) self.flush(true); });
          window.addEventListener("pagehide", function () { self.flush(true); });
        },
        todayMin: function () { return (this.stats.today || 0) + this.pending / 60; },
        goalPct: function () { return this.stats.goal ? Math.min(100, Math.round(100 * this.todayMin() / this.stats.goal)) : (this.todayMin() ? 100 : 0); },
        todayText: function () {
          var n = Math.floor(this.todayMin());
          return this.stats.goal ? T("today").replace("%(n)s", n).replace("%(goal)s", this.stats.goal) : T("todayNoGoal").replace("%(n)s", n);
        },
        weekPct: function (w) {
          var top = Math.max(this.stats.goal || 0, Math.max.apply(null, (this.stats.week || []).map(function (x) { return x.min; }).concat([1])));
          return w.min ? Math.max(6, Math.round(100 * w.min / top)) : 0;
        },
        setRemind: function (v) {           // (a time box sends a change for the hour, then the minutes: the last one counts)
          var self = this;
          clearTimeout(this.remindTimer);
          this.remindTimer = setTimeout(function () { self.sendRemind(v); }, 900);
        },
        sendRemind: function (v) {
          var self = this;
          this.post({ action: "goal", remind: v || "" }).then(function (r) {
            if (r && r.stats) { self.stats = Object.assign(r.stats, { today: self.stats.today }); W.cfg.readRemind = v; W.toast(v ? T("remindSet").replace("%(time)s", v) : T("remindOff")); }
            else W.toast(T("notSaved"), "warn");
          });
        },
        setGoal: function (n) {
          var self = this, goal = Math.max(0, Math.min(240, n));
          this.stats.goal = goal;
          this.post({ action: "goal", goal: goal }).then(function (r) { if (r && r.stats) self.stats = Object.assign(r.stats, { today: self.stats.today }); });
        },

        /* ── saving ── */
        fields: function (extra) {
          var c = this.cur(), f = { kind: this.data.kind, book: this.data.book || "", chapter: c.key };
          return Object.assign(f, extra || {});
        },
        post: function (fields, leaving) {
          var body = new FormData();
          body.append("csrfmiddlewaretoken", csrf());
          Object.keys(fields).forEach(function (k) { body.append(k, fields[k]); });
          if (leaving && navigator.sendBeacon) { navigator.sendBeacon(this.data.api, body); return Promise.resolve(null); }
          return fetch(this.data.api, { method: "POST", body: body, credentials: "same-origin", headers: { "X-CSRFToken": csrf() } })
            .then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; });
        },
        save: function (extra) {
          var self = this, c = this.cur(), add = Math.floor(this.pending);
          if (extra && extra.position != null) this.progress[c.key] = Object.assign({}, this.prog(c.key), { position: Math.max(this.prog(c.key).position || 0, extra.position) });
          this.pending -= add;
          return this.post(this.fields(Object.assign({ seconds: add }, extra || {}))).then(function (r) {
            if (r && r.stats) { self.stats = r.stats; } else self.pending += add;       // not sent: counted with the next one
          });
        },
        flush: function (leaving) {
          var add = Math.floor(this.pending); if (!add && !leaving) return;
          this.pending -= add;
          var f = this.fields({ seconds: add, position: this.pos });
          if (leaving) { this.post(f, true); this.stats.today = (this.stats.today || 0) + add / 60; return; }
          var self = this;
          this.post(f).then(function (r) { if (r && r.stats) self.stats = r.stats; else self.pending += add; });
        },

        /* ── text and colours ── */
        vars: function () {
          var p = this.prefs;
          return "--rd-size:" + p.size + "px;--rd-lh:" + p.lh + ";--rd-width:" + p.width + "ch";
        },
        set: function (k, v) {
          this.prefs[k] = v; W.store(PREFS, this.prefs);
          if (k === "theme") d.documentElement.setAttribute("data-rtheme", v);          // (the page around it too)
          if (k === "bionic") this.bionic(v);
          if (k === "focus") { this.markFocus(); if (v) W.toast(T("focusOn")); }
          if (k === "quiz") this.hideAnswers();
          var self = this; this.$nextTick(function () { self.layout(); self.measure(); });
        },
        size: function (by) { this.set("size", Math.max(14, Math.min(32, this.prefs.size + by))); },

        /* Bold word starts: the first half of each word in bold — the eye jumps from one to the next */
        bionic: function (on, part) {
          var el = part || this.$refs.text;
          if (!on) { el.querySelectorAll("b.rd-bw").forEach(function (b) { b.replaceWith(d.createTextNode(b.textContent)); }); el.normalize(); return; }
          if (!part && el.querySelector("b.rd-bw")) return;
          var w = d.createTreeWalker(el, NodeFilter.SHOW_TEXT, { acceptNode: function (n) {
            return n.parentElement && n.parentElement.closest("pre, code, .katex, a, mark, b.rd-bw, svg") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT; } }), list = [], n;
          while ((n = w.nextNode())) if (n.data.trim()) list.push(n);
          list.forEach(function (node) {
            var frag = d.createDocumentFragment();
            node.data.split(/(\s+)/).forEach(function (part) {
              if (!part.trim() || part.length < 2) { frag.appendChild(d.createTextNode(part)); return; }
              var cut = Math.ceil(part.length / 2), b = d.createElement("b"); b.className = "rd-bw"; b.textContent = part.slice(0, cut);
              frag.appendChild(b); frag.appendChild(d.createTextNode(part.slice(cut)));
            });
            node.replaceWith(frag);
          });
        },
        /* Focus line: only the part nearest the middle of the screen is bright */
        blocks: function () { return Array.prototype.filter.call(this.$refs.text.querySelectorAll(BLOCKS), function (b) { return !b.parentElement.closest("li, blockquote, table, .wn-code"); }); },
        markFocus: function () {
          var list = this.blocks(), mid = innerHeight * 0.42, best = null, gap = 1e9;
          list.forEach(function (b) { b.classList.remove("rd-here", "rd-near"); });
          if (!this.prefs.focus && !this.speaking) return;
          if (this.speaking && this.at >= 0) { var s = this.speakList[this.at]; if (s) s.classList.add("rd-here"); return; }
          list.forEach(function (b) { var r = b.getBoundingClientRect(), g = Math.abs((r.top + r.bottom) / 2 - mid); if (g < gap) { gap = g; best = b; } });
          if (best) {
            best.classList.add("rd-here");
            // a heading (an exam question): what's under it, up to the next heading, stays bright with it
            var hd = /^H[1-6]$/.test(best.tagName) ? best : null, base = best.parentElement.classList.contains("rd-ans") ? best.parentElement : best;
            if (!hd) for (var p = base.previousElementSibling; p; p = p.previousElementSibling) { if (/^H[1-6]$/.test(p.tagName)) { if (+p.tagName[1] >= 3) hd = p; break; } }
            if (hd) for (var n = hd; n; n = n.nextElementSibling) { if (n !== hd && /^H[1-6]$/.test(n.tagName)) break; n.classList.add("rd-near"); }
          }
        },
        stepFocus: function (dir) {
          var list = this.blocks(), at = list.findIndex(function (b) { return b.classList.contains("rd-here"); }), to = list[Math.max(0, Math.min(list.length - 1, at + dir))];
          if (to) { var r = to.getBoundingClientRect(); window.scrollBy({ top: (r.top + r.bottom) / 2 - innerHeight * 0.42, behavior: "smooth" }); }
        },

        /* ── listening (the browser reads aloud, part by part; Bangla with a Bangla voice where there is one) ── */
        listen: function () {
          if (!("speechSynthesis" in window)) { W.toast(T("noVoice"), "warn"); return; }
          if (this.markPlayer) this.markPlayer.stop();
          if (this.speaking) { this.stopSpeaking(); this.listenPaused = true; return; }
          this.speakList = this.spoken();
          var from = this.at >= 0 && this.listenPaused ? this.at : Math.max(0, this.speakList.findIndex(function (b) { return b.getBoundingClientRect().bottom > innerHeight * 0.2; }));
          this.say(from);
        },
        spoken: function () { return this.blocks().filter(function (b) { return b.textContent.trim() && b.tagName !== "PRE" && !b.classList.contains("wn-code"); }); },
        say: function (i) {
          var self = this;
          if (!this.speakList) return;
          speechSynthesis.cancel();
          if (i >= this.speakList.length) {                         // the end of the chapter: on into the next
            this.speaking = false; this.at = -1;
            if (this.idx < this.chapters.length - 1) { this.listenPaused = "next"; this.finished(); this.go(this.idx + 1); } else { this.listenPaused = false; this.finished(); }
            return;
          }
          i = Math.max(0, i); this.at = i; this.speaking = true; this.listenPaused = false;
          var block = this.speakList[i], text = block.textContent.replace(/\s+/g, " ").trim();
          // a sentence at a time (long ones get cut off otherwise), each split into its Bangla and English parts,
          // every part read by a voice of its own language (speech.js)
          var parts = [], k = 0;
          (text.match(/[^.!?।]+[.!?।]*\s*/g) || [text]).forEach(function (s) { parts = parts.concat(Speak.plan(s, self.prefs)); });
          if (!this.warnedBn && parts.some(function (p) { return p.skip; })) {
            this.warnedBn = true;
            W.toast(T("noBangla"), "warn");
          }
          parts = parts.filter(function (p) { return !p.skip && p.text.trim(); });
          this.markFocus();
          var r = block.getBoundingClientRect();
          if (r.top < 80 || r.bottom > innerHeight - 80) window.scrollBy({ top: r.top - innerHeight * 0.35, behavior: "smooth" });
          var speakNext = function () {
            if (!self.speaking || self.at !== i) return;
            if (k >= parts.length) { self.say(i + 1); return; }
            var u = Speak.utter(parts[k++], self.prefs.rate);
            u.onend = speakNext; u.onerror = function () { if (self.speaking && self.at === i) speakNext(); };
            speechSynthesis.speak(u);
          };
          speakNext();
          this.active();
        },
        setVoice: function (lang, uri) {
          this.set(lang === "bn" ? "voiceBn" : "voiceEn", uri);
          if (this.speaking) { this.stopSpeaking(); this.listen(); }
        },
        testVoices: function () { if (this.speaking) this.stopSpeaking(); Speak.test(this.prefs, this.prefs.rate); },
        stopSpeaking: function () {
          if ("speechSynthesis" in window) speechSynthesis.cancel();
          this.speaking = false;
          this.blocks().forEach(function (b) { b.classList.remove("rd-here"); });
          this.markFocus();
        },

        /* ── contents in your own order (a note book) ── */
        sortable: function () {
          var self = this;
          if (!this.data.canOrder || !window.Sortable) return;
          Sortable.create(this.$refs.tocList, {
            handle: ".rd-toc-grip", animation: 150,
            onEnd: function (e) {
              if (e.oldIndex === e.newIndex) return;
              var key = self.cur().key, moved = self.chapters.splice(e.oldIndex, 1)[0];
              self.chapters.splice(e.newIndex, 0, moved);
              // a long note's parts go together: the note moves to where its part was put, its parts in their order
              var order = [], byNote = {};
              self.chapters.forEach(function (c) { var n = String(c.note || c.key); if (!byNote[n]) { byNote[n] = []; order.push(n); } byNote[n].push(c); });
              if (moved.pieces) { order.splice(order.indexOf(String(moved.note)), 1); var at = self.chapters.indexOf(moved), before = self.chapters.slice(0, at).filter(function (c) { return String(c.note) !== String(moved.note); }).map(function (c) { return String(c.note || c.key); }); var after = before.length ? order.indexOf(before[before.length - 1]) + 1 : 0; order.splice(after, 0, String(moved.note)); }
              self.chapters = [].concat.apply([], order.map(function (n) { return byNote[n].sort(function (a, b) { return (a.piece || 0) - (b.piece || 0); }); }));
              self.idx = self.chapters.findIndex(function (c) { return c.key === key; });
              self.post({ action: "order", ids: order.join(",") }).then(function (r) { if (r && r.ok) W.toast(T("orderSaved")); });
            },
          });
        },

        /* ── background sound (static/js/ambient.js): M pauses it for now, and plays it again ── */
        hushed: false,
        mute: function () {
          if (Ambient.why !== "reading") { this.snd = true; return; }        // nothing chosen to read with yet: the mixer
          Ambient.toggleMute(); this.hushed = Ambient.muted();
        },

        /* ── keys ── */
        keys: function () {
          var self = this;
          d.addEventListener("keydown", function (e) {
            if (typing(e) || e.ctrlKey || e.metaKey || e.altKey || d.querySelector("dialog[open]")) return;
            var k = e.key;
            if (k === "Escape") { if (self.toc || self.aa || self.snd || self.goalOpen) { self.toc = self.aa = self.snd = self.goalOpen = false; e.preventDefault(); } else if (self.speaking) self.stopSpeaking(); return; }
            if (k === "ArrowRight" || k === "n") { e.preventDefault(); self.go(self.idx + 1); }
            else if (k === "ArrowLeft" || k === "p") { e.preventDefault(); self.go(self.idx - 1); }
            else if (k === "t" || k === "T") { e.preventDefault(); self.toc = !self.toc; }
            else if (k === "a" || k === "A") { e.preventDefault(); self.aa = !self.aa; }
            else if (k === "l" || k === "L") { e.preventDefault(); self.listen(); }
            else if (k === "s" || k === "S") { e.preventDefault(); self.snd = !self.snd; }
            else if (k === "]") { e.preventDefault(); self.stepSection(1); }
            else if (k === "[") { e.preventDefault(); self.stepSection(-1); }
            else if ((k === "q" || k === "Q") && self.data.kind === "exam") { e.preventDefault(); self.set("quiz", !self.prefs.quiz); }
            else if ((k === "m" || k === "M") && window.Ambient) { e.preventDefault(); self.mute(); }
            else if (k === "f" || k === "F") { e.preventDefault(); self.set("focus", !self.prefs.focus); }
            else if (k === "+" || k === "=") { e.preventDefault(); self.size(1); }
            else if (k === "-") { e.preventDefault(); self.size(-1); }
            else if (self.prefs.focus && (k === "ArrowDown" || k === "ArrowUp")) { e.preventDefault(); self.stepFocus(k === "ArrowDown" ? 1 : -1); }
          });
        },
      };
    });
  });
}());
