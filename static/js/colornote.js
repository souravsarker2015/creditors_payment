/* A note with styled parts — a small rich-text editor (core/colornote.py, core/widgets/color_note.html).
   The box (contenteditable) shows the styles; what's saved is the text with markers:
   "[[red]]late[[/]]", "[[on yellow]]ask[[/]]", "[[b u red on yellow]]all of it[[/]]".

   Toolbar: undo, redo · bold, italic, underline · text colour, highlight (the button gives the last one used, its ▾
   opens the colours) · clear. Keys: Ctrl/⌘+B, I, U, Z, Shift+Z / Y. With words selected a button styles them (and they
   stay selected, so more can follow); pressed again it takes the style off. With nothing selected it's for what you
   type next. The list button starts the lines with "• "; Enter goes on with a list ("• " or "1. "), and once more on an empty
   line ends it; "- " at the start of a line becomes "• ". Pasting brings plain text only. The box is redrawn after each change, so undo is the editor's own. */
(function () {
  var FG = ["red", "amber", "green", "blue", "purple", "gray"], BG = ["yellow", "green", "blue", "pink", "orange", "purple"];
  var FLAGS = ["b", "i", "u"];
  var RX = /\[\[([a-z ]{1,40})\]\]([\s\S]*?)\[\[\/\]\]/g;

  function plainStyle() { return { fg: null, bg: null, b: false, i: false, u: false }; }
  function same(a, b) { return a.fg === b.fg && a.bg === b.bg && a.b === b.b && a.i === b.i && a.u === b.u; }
  function styled(r) { return !!(r.fg || r.bg || r.b || r.i || r.u); }
  function withText(st, t) { return { fg: st.fg, bg: st.bg, b: st.b, i: st.i, u: st.u, t: t }; }

  /* the inside of a marker → a style, or null when it isn't one of ours (then it stays as typed) */
  function readTag(tag) {
    var w = tag.split(" "), st = plainStyle(), k = 0, seen = {};
    while (k < w.length && FLAGS.indexOf(w[k]) >= 0 && !seen[w[k]]) { seen[w[k]] = st[w[k]] = true; k++; }
    if (k < w.length && FG.indexOf(w[k]) >= 0) st.fg = w[k++];
    if (k + 1 < w.length && w[k] === "on" && BG.indexOf(w[k + 1]) >= 0) { st.bg = w[k + 1]; k += 2; }
    return k === w.length && styled(st) ? st : null;
  }

  function tagOf(r) {
    var out = FLAGS.filter(function (f) { return r[f]; });
    if (r.fg) out.push(r.fg);
    if (r.bg) out.push("on " + r.bg);
    return out.join(" ");
  }

  /* text with markers → [{fg, bg, b, i, u, t}] */
  function parse(text) {
    var out = [], i = 0, pos = 0, m, st;
    text = text || "";
    for (;;) {
      RX.lastIndex = pos;
      if (!(m = RX.exec(text))) break;
      st = readTag(m[1]);
      if (!st) { pos = m.index + 2; continue; }
      pos = m.index + m[0].length;
      if (m.index > i) out.push(withText(plainStyle(), text.slice(i, m.index)));
      if (m[2]) out.push(withText(st, m[2]));
      i = pos;
    }
    if (i < text.length) out.push(withText(plainStyle(), text.slice(i)));
    return out;
  }

  function merge(runs) {
    var out = [];
    runs.forEach(function (r) {
      var last = out[out.length - 1];
      if (!r.t) return;
      if (last && same(last, r)) last.t += r.t; else out.push(withText(r, r.t));
    });
    return out;
  }

  function serialize(runs) {
    return merge(runs).map(function (r) {
      return !styled(r) || !r.t.trim() ? r.t : "[[" + tagOf(r) + "]]" + r.t + "[[/]]";
    }).join("");
  }

  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\n/g, "<br>");
  }

  function toHtml(runs) {
    var html = merge(runs).map(function (r) {
      if (!styled(r)) return esc(r.t);
      var cls = "cn" + FLAGS.map(function (f) { return r[f] ? " cn-" + f : ""; }).join("") + (r.fg ? " cn-" + r.fg : "") + (r.bg ? " cn-on-" + r.bg : "");
      return '<span class="' + cls + '" data-fg="' + (r.fg || "") + '" data-bg="' + (r.bg || "") + '" data-s="'
        + FLAGS.filter(function (f) { return r[f]; }).join("") + '">' + esc(r.t) + "</span>";
    }).join("");
    return /\n$/.test(runs.length ? runs[runs.length - 1].t : "") ? html + "<br>" : html;  // the last empty line shows
  }

  /* [{style…, t}] from the box (or a piece of it): line breaks from <br> and the <div>s the browser adds on Enter;
     our spans say their style, and a <b>/<i>/<u> the browser put in is understood too */
  function walk(node, st, out) {
    node.childNodes.forEach(function (n, idx) {
      if (n.nodeType === 3) {
        out.push(withText(st, n.nodeValue));
      } else if (n.nodeName === "BR") {
        out.push(withText(st, "\n"));
      } else if (n.nodeType === 1) {
        if (/^(DIV|P)$/.test(n.nodeName) && (idx > 0 || out.length)) out.push(withText(st, "\n"));
        var inner = withText(st, ""), fg = n.getAttribute("data-fg"), bg = n.getAttribute("data-bg"), s = n.getAttribute("data-s");
        if (fg !== null) inner.fg = fg || null;
        if (bg !== null) inner.bg = bg || null;
        if (s !== null) FLAGS.forEach(function (f) { inner[f] = s.indexOf(f) >= 0; });
        if (/^(B|STRONG)$/.test(n.nodeName)) inner.b = true;
        if (/^(I|EM)$/.test(n.nodeName)) inner.i = true;
        if (n.nodeName === "U") inner.u = true;
        if (/^(DIV|P)$/.test(n.nodeName) && !n.textContent && n.querySelectorAll("br").length === 1) return;     // an empty line: the <div> said so already
        walk(n, inner, out);
      }
    });
    return out;
  }

  /* (an emptied box keeps one <br> of the browser's: that isn't a line) */
  function read(box) { return !box.textContent && box.querySelectorAll("br").length < 2 ? [] : walk(box, plainStyle(), []); }
  function textOf(runs) { return runs.map(function (r) { return r.t; }).join(""); }

  function chars(runs) {
    var out = [];
    runs.forEach(function (r) { for (var k = 0; k < r.t.length; k++) out.push(withText(r, r.t[k])); });
    return out;
  }

  /* a point in the box (node, offset) → a place in the text */
  function offsetAt(box, node, off) {
    var r = document.createRange();
    r.setStart(box, 0);
    r.setEnd(node, off);
    return textOf(walk(r.cloneContents(), plainStyle(), [])).length;
  }

  /* a place in the text → a point in the box (as toHtml draws it: text, <br>, spans) */
  function pointAt(box, pos) {
    var leaves = [];
    (function collect(n) {
      n.childNodes.forEach(function (c) { if (c.nodeType === 3 || c.nodeName === "BR") leaves.push(c); else collect(c); });
    })(box);
    for (var i = 0; i < leaves.length; i++) {
      var leaf = leaves[i];
      if (leaf.nodeType === 3) {
        if (pos <= leaf.nodeValue.length) return [leaf, pos];
        pos -= leaf.nodeValue.length;
      } else {
        var at = Array.prototype.indexOf.call(leaf.parentNode.childNodes, leaf);
        if (pos === 0) return [leaf.parentNode, at];
        pos -= 1;
        if (pos === 0) return [leaf.parentNode, at + 1];
      }
    }
    return [box, box.childNodes.length];
  }

  /* a line of a list: "• milk", "2. rice" */
  var ITEM = /^(?:•|([0-9]{1,2})\.) /;
  function lineAt(text, pos) {
    var from = text.lastIndexOf("\n", pos - 1) + 1, to = text.indexOf("\n", pos);
    if (to < 0) to = text.length;
    return { from: from, to: to, text: text.slice(from, to) };
  }
  function letters(text) { return text.split("").map(function (ch) { return withText(plainStyle(), ch); }); }

  document.addEventListener("alpine:init", function () {
    window.Alpine.data("colorNote", function () {
      return {
        last: null,                 // [start, end] of the words last selected in the box
        cur: plainStyle(),          // the style where the selection is (the pressed buttons)
        pending: null,              // nothing selected, a button pressed: the style for what's typed next
        lastFg: "red", lastBg: "yellow",
        menu: "",                   // "fg" | "bg": a colour list open
        tip: false,
        past: [], future: [], typedAt: 0,
        init: function () {
          var self = this;
          this.draw(this.$refs.store.value);
          this._watch = function () { self.track(); };
          document.addEventListener("selectionchange", this._watch);
        },
        destroy: function () { document.removeEventListener("selectionchange", this._watch); },

        draw: function (text) {
          this.$refs.area.innerHTML = toHtml(parse(text));
          this.keep(text);
        },
        sync: function () {
          var text = serialize(read(this.$refs.area)).replace(/\n$/, "");
          this.keep(text);
        },
        keep: function (text) {
          var store = this.$refs.store, moved = store.value !== text;
          store.value = text;
          this.$refs.area.setAttribute("data-empty", text ? "0" : "1");
          if (moved) store.dispatchEvent(new CustomEvent("cn-change", { bubbles: true }));       // for a page that shows it (filelook)
        },
        /* put words in where the cursor was, or at the end (a page's own buttons) */
        insert: function (text) {
          var area = this.$refs.area, all, at;
          this.sync();
          this.remember();
          all = chars(read(area));
          at = this.last ? this.last : [all.length, all.length];
          var add = text.split("").map(function (ch) { return withText(plainStyle(), ch); });
          all.splice.apply(all, [Math.min(at[0], all.length), at[1] - at[0]].concat(add));
          this.draw(serialize(merge(all)).replace(/\n$/, ""));
          this.select(at[0] + add.length, at[0] + add.length);
          this.track();
        },
        select: function (s, e) {
          var area = this.$refs.area, a = pointAt(area, s), b = pointAt(area, e), r = document.createRange(), sel = window.getSelection();
          area.focus();
          r.setStart(a[0], a[1]);
          r.setEnd(b[0], b[1]);
          sel.removeAllRanges();
          sel.addRange(r);
          this.last = [s, e];
        },

        /* where the selection is, and the style of its words (to show the pressed buttons) */
        track: function () {
          var area = this.$refs.area, sel = window.getSelection();
          var range = sel.rangeCount ? sel.getRangeAt(0) : null;
          if (!range || !area.contains(range.startContainer) || !area.contains(range.endContainer)) {
            // keep the words picked while moving to the toolbar with the keyboard; otherwise nothing is selected any more
            if (!(this.$refs.tools && this.$refs.tools.contains(document.activeElement))) {
              this.last = null;
              this.pending = null;
              this.cur = plainStyle();
            }
            return;
          }
          var s = offsetAt(area, range.startContainer, range.startOffset), e = offsetAt(area, range.endContainer, range.endOffset);
          var span = [Math.min(s, e), Math.max(s, e)];
          if (this.pending && (!this.last || span[0] !== this.last[0] || span[1] !== span[0])) this.pending = null;   // moved away
          this.last = span;
          var all = chars(read(area)), at = span[0] < span[1] ? span[0] : span[0] - 1;
          this.cur = this.pending || (at >= 0 && at < all.length ? withText(all[at], "") : plainStyle());
        },
        on: function (attr, value) {
          var c = this.cur;
          return value === undefined ? !!c[attr] : c[attr] === value;
        },

        remember: function () {
          this.past.push({ text: this.$refs.store.value, span: this.last ? this.last.slice() : [0, 0] });
          if (this.past.length > 100) this.past.shift();
          this.future = [];
        },
        undo: function () { this.step(this.past, this.future); },
        redo: function () { this.step(this.future, this.past); },
        step: function (from, to) {
          this.sync();
          if (!from.length) { this.$refs.area.focus(); return; }
          to.push({ text: this.$refs.store.value, span: this.last ? this.last.slice() : [0, 0] });
          var snap = from.pop();
          this.draw(snap.text);
          this.select(snap.span[0], snap.span[1]);
          this.pending = null;
          this.track();
        },

        /* style the selected words: attr "b" | "i" | "u" (on/off), "fg" | "bg" (a colour; the same one or "" takes it off),
           "clear" (everything off). Nothing selected: the style is for what's typed next. */
        apply: function (attr, value) {
          var area = this.$refs.area;
          this.menu = "";
          if (attr === "fg" && value) this.lastFg = value;
          if (attr === "bg" && value) this.lastBg = value;
          this.track();
          var span = this.last;
          if (!span) {
            this.showTip();
            area.focus();
            return;
          }
          if (span[0] === span[1]) {                            // a caret: for what's typed next
            var p = this.pending || withText(this.cur, "");
            if (attr === "clear") p = plainStyle();
            else if (FLAGS.indexOf(attr) >= 0) p[attr] = !p[attr];
            else p[attr] = p[attr] === value || !value ? null : value;
            this.select(span[0], span[0]);
            this.pending = p;
            this.cur = p;
            return;
          }
          this.tip = false;
          this.sync();
          this.remember();
          var all = chars(read(area)), s = span[0], e = Math.min(span[1], all.length), part = all.slice(s, e);
          var words = part.filter(function (c) { return c.t.trim(); });
          if (!words.length) words = part;
          if (attr === "clear") {
            part.forEach(function (c) { c.fg = c.bg = null; c.b = c.i = c.u = false; });
          } else if (FLAGS.indexOf(attr) >= 0) {
            var allOn = words.every(function (c) { return c[attr]; });
            part.forEach(function (c) { c[attr] = !allOn; });
          } else {
            var had = value && words.every(function (c) { return c[attr] === value; });
            part.forEach(function (c) { c[attr] = had ? null : (value || null); });
          }
          this.draw(serialize(merge(all)).replace(/\n$/, ""));
          this.select(s, e);                                     // still selected: more can follow
          this.track();
        },
        /* the lines of the selection become a list, or stop being one */
        list: function () {
          var area = this.$refs.area;
          this.menu = "";
          this.track();
          if (!this.last) {
            if (textOf(read(area)).trim()) { this.showTip(); area.focus(); return; }
            this.last = [0, 0];                                  // an empty note: the list starts it
          }
          this.sync();
          this.remember();
          var all = chars(read(area)), text = textOf(all), s = this.last[0], e = Math.min(this.last[1], text.length), at = [], pos = lineAt(text, s).from;
          for (;;) {
            var line = lineAt(text, pos);
            at.push(line);
            pos = line.to + 1;
            if (pos > e || line.to >= text.length) break;
          }
          var some = at.filter(function (l) { return l.text.trim(); });
          if (!some.length) some = at.slice(0, 1);
          var off = some.every(function (l) { return ITEM.test(l.text); }), first = s, last = e;
          some.slice().reverse().forEach(function (l) {
            var m = ITEM.exec(l.text), had = m ? m[0].length : 0, add = off ? [] : letters("• ");
            all.splice.apply(all, [l.from, had].concat(add));
            if (l.from <= s) first = Math.max(l.from, s + add.length - had);
            last += add.length - had;
          });
          this.draw(serialize(merge(all)).replace(/\n$/, ""));
          this.select(first, Math.max(first, last));
          this.track();
        },
        /* "- " typed at the start of a line: "• " */
        list1: function (l) {
          this.sync();
          this.remember();
          var all = chars(read(this.$refs.area));
          all.splice.apply(all, [l.from, 1].concat(letters("• ")));
          this.draw(serialize(merge(all)).replace(/\n$/, ""));
          this.select(l.from + 2, l.from + 2);
          this.track();
        },
        /* Enter inside a list. True when it was handled here. */
        nextItem: function () {
          var all = chars(read(this.$refs.area)), text = textOf(all), s = this.last[0], line = lineAt(text, s), m = ITEM.exec(line.text), to;
          if (!m || s - line.from < m[0].length) return false;
          this.sync();
          this.remember();
          if (!line.text.slice(m[0].length).trim()) {            // an empty one: the list ends here
            all.splice(line.from, line.text.length);
            to = line.from;
          } else {
            var add = letters("\n" + (m[1] ? (+m[1] + 1) + ". " : "• "));
            all.splice.apply(all, [s, this.last[1] - s].concat(add));
            to = s + add.length;
          }
          this.draw(serialize(merge(all)).replace(/\n$/, to === line.from ? "\n" : ""));
          this.select(to, to);
          this.track();
          return true;
        },
        showTip: function () {
          this.tip = true;
          clearTimeout(this._tip);
          this._tip = setTimeout(function () { this.tip = false; }.bind(this), 2600);
        },

        /* typing: undo steps a few words at a time; a style picked with nothing selected goes on the next letters;
           the browser's own bold / undo (keys, menus) go through the editor instead */
        beforeInput: function (e) {
          var t = e.inputType;
          if (t === "historyUndo") { e.preventDefault(); this.undo(); return; }
          if (t === "historyRedo") { e.preventDefault(); this.redo(); return; }
          if (t === "formatBold" || t === "formatItalic" || t === "formatUnderline") {
            e.preventDefault();
            this.apply({ formatBold: "b", formatItalic: "i", formatUnderline: "u" }[t]);
            return;
          }
          if (t && t.indexOf("format") === 0) { e.preventDefault(); return; }       // no fonts, sizes… from the browser
          if (t === "insertParagraph" || t === "insertLineBreak") {
            this.track();
            if (this.last && this.nextItem()) { e.preventDefault(); return; }
          }
          if (t === "insertText" && e.data === " ") this.track();
          if (t === "insertText" && e.data === " " && this.last && this.last[0] === this.last[1]) {
            var now = textOf(read(this.$refs.area)), l = lineAt(now, this.last[0]);
            if (/^[-*]$/.test(l.text) && this.last[0] === l.to) { e.preventDefault(); this.list1(l); return; }
          }
          if (Date.now() - this.typedAt > 1200 || /^(insertParagraph|insertLineBreak|delete)/.test(t)) { this.sync(); this.remember(); }
          this.typedAt = Date.now();
          if (this.pending && t === "insertText" && e.data && this.last && this.last[0] === this.last[1]) {
            e.preventDefault();
            this.sync();
            var all = chars(read(this.$refs.area)), at = this.last[0], p = this.pending;
            var add = e.data.split("").map(function (ch) { return withText(p, ch); });
            all.splice.apply(all, [at, 0].concat(add));
            this.draw(serialize(merge(all)).replace(/\n$/, ""));
            this.select(at + add.length, at + add.length);
            this.pending = e.data.trim() ? null : p;              // a space alone keeps no style: wait for a letter
            this.track();
          }
        },
        keys: function (e) {
          if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
          var k = e.key.toLowerCase();
          if (k === "b" || k === "i" || k === "u") { e.preventDefault(); this.apply(k); }
          else if (k === "z" && !e.shiftKey) { e.preventDefault(); this.undo(); }
          else if ((k === "z" && e.shiftKey) || k === "y") { e.preventDefault(); this.redo(); }
        },
        pastePlain: function (e) {
          var text = (e.clipboardData || window.clipboardData).getData("text/plain");
          this.sync();
          this.remember();
          document.execCommand("insertText", false, text);
          this.sync();
        },
      };
    });
  });
})();
