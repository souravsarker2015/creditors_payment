/* A note with coloured parts (core/colornote.py, core/widgets/color_note.html).
   The box (contenteditable) shows the colours; what's saved is the text with markers: "[[red]]late[[/]]".
   Select words, press a colour — or "A" for none. Pasting brings plain text only. */
(function () {
  var RX = /\[\[(red|amber|green|blue|purple)\]\]([\s\S]*?)\[\[\/\]\]/g;

  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\n/g, "<br>");
  }

  function toHtml(text) {
    var out = "", i = 0, m;
    RX.lastIndex = 0;
    while ((m = RX.exec(text || ""))) {
      out += esc(text.slice(i, m.index));
      if (m[2]) out += '<span class="cn cn-' + m[1] + '" data-c="' + m[1] + '">' + esc(m[2]) + "</span>";
      i = m.index + m[0].length;
    }
    return out + esc((text || "").slice(i));
  }

  /* [[colour, text]…] from the box: line breaks from <br> and the <div>s the browser adds on Enter */
  function parts(node, color, out) {
    node.childNodes.forEach(function (n, idx) {
      if (n.nodeType === 3) {
        out.push([color, n.nodeValue]);
      } else if (n.nodeName === "BR") {
        out.push([color, "\n"]);
      } else if (n.nodeType === 1) {
        var block = /^(DIV|P)$/.test(n.nodeName);
        if (block && (idx > 0 || out.length)) out.push([color, "\n"]);
        var c = n.getAttribute("data-c");
        parts(n, c === null ? color : (c || null), out);
      }
    });
    return out;
  }

  function toText(box) {
    var list = parts(box, null, []), merged = [];
    list.forEach(function (p) {
      var last = merged[merged.length - 1];
      if (last && last[0] === p[0]) last[1] += p[1]; else merged.push([p[0], p[1]]);
    });
    var text = merged.map(function (p) {
      if (!p[0] || !p[1].trim()) return p[1];
      return "[[" + p[0] + "]]" + p[1] + "[[/]]";
    }).join("");
    return text.replace(/\n$/, "");
  }

  document.addEventListener("alpine:init", function () {
    window.Alpine.data("colorNote", function () {
      return {
        init: function () {
          this.$refs.area.innerHTML = toHtml(this.$refs.store.value);
          this.$refs.area.setAttribute("data-empty", this.$refs.store.value ? "0" : "1");
        },
        sync: function () {
          var text = toText(this.$refs.area);
          this.$refs.store.value = text;
          this.$refs.area.setAttribute("data-empty", text ? "0" : "1");
        },
        paint: function (color) {
          var area = this.$refs.area, sel = window.getSelection();
          if (!sel.rangeCount) return;
          var range = sel.getRangeAt(0);
          if (range.collapsed || !area.contains(range.commonAncestorContainer)) {
            area.focus();
            return;
          }
          var text = range.toString();
          range.deleteContents();
          var span = document.createElement("span");
          span.setAttribute("data-c", color || "");
          if (color) span.className = "cn cn-" + color;
          span.textContent = text;
          range.insertNode(span);
          this.sync();
          var keep = this.$refs.store.value;
          area.innerHTML = toHtml(keep);           // tidy: no spans inside spans
          area.focus();
          var r = document.createRange();
          r.selectNodeContents(area);
          r.collapse(false);
          sel.removeAllRanges();
          sel.addRange(r);
        },
        pastePlain: function (e) {
          var text = (e.clipboardData || window.clipboardData).getData("text/plain");
          document.execCommand("insertText", false, text);
          this.sync();
        },
      };
    });
  });
})();
