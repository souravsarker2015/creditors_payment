/* FinTrack: "Send it…" in the Download menus: the PDF goes straight to WhatsApp, email or whatever the phone offers, without looking
   for it among the downloads. Only where the browser can hand over files (phones mostly); elsewhere the button stays hidden (app.css).
   The phone wants the tap to be fresh: if making the file took too long, the button says it's ready and the next tap sends it. */
(function () {
    function able() {
        try { return !!(navigator.canShare && navigator.share && navigator.canShare({ files: [new File(["x"], "x.pdf", { type: "application/pdf" })] })); } catch (e) { return false; }
    }
    if (!able()) return;
    document.documentElement.classList.add("can-send-files");

    function address(btn) {
        var link = btn.closest("[data-files]").querySelector('a[href*="export=pdf"]'), url = new URL(link.href, location.href);
        if (btn.dataset.lang) url.searchParams.set("file_lang", btn.dataset.lang);
        return url.href;
    }
    function say(btn, key) {
        var el = btn.querySelector("[data-say]") || btn;
        if (!btn.dataset.usual) btn.dataset.usual = el.textContent;
        el.textContent = key ? btn.dataset[key] : btn.dataset.usual;
    }
    function name(r) {
        var m = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "");
        return m ? m[1] : "file.pdf";
    }
    function hand(btn, kept) {
        return navigator.share({ files: [kept.file] }).then(function () { btn.kept = null; say(btn); }, function (e) {
            if (e && e.name === "NotAllowedError") { say(btn, "ready"); return; }      // the tap was too long ago: one more
            btn.kept = null; say(btn);                                                 // closed without sending
        });
    }
    document.addEventListener("click", function (ev) {
        var btn = ev.target.closest && ev.target.closest("[data-send-file]");
        if (!btn) return;
        ev.preventDefault();
        if (btn.getAttribute("aria-busy") === "true") return;
        var url = address(btn);
        if (btn.kept && btn.kept.url === url) { hand(btn, btn.kept); return; }
        btn.setAttribute("aria-busy", "true"); say(btn, "busy");
        fetch(url, { credentials: "same-origin" }).then(function (r) {
            if (!r.ok || (r.headers.get("Content-Type") || "").indexOf("application/pdf") !== 0) throw new Error("no file");
            return r.blob().then(function (b) {
                btn.kept = { url: url, file: new File([b], name(r), { type: "application/pdf" }) };
                btn.removeAttribute("aria-busy");
                return hand(btn, btn.kept);
            });
        }).catch(function () { btn.removeAttribute("aria-busy"); btn.kept = null; say(btn, "fail"); });
    });
})();
