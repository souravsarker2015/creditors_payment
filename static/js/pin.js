/* The PIN before a big action (server side: apps/accounts/bigstep.py, box: templates/partials/pin.html).
 *
 * A form or link whose address is on the server's list waits here: the PIN is typed over the page, and only then does it go,
 * with everything that was filled in. A right PIN counts for as long as the server says. Without this file the server asks on
 * a page of its own, so nothing depends on it.
 */
(function () {
    "use strict";
    var d = document, box = d.getElementById("ft-pin"), list = d.getElementById("ft-big");
    if (!box || !box.showModal || !list) return;
    var BIG = JSON.parse(list.textContent).map(function (b) { return { methods: b[0].split(" "), at: new RegExp(b[1]), why: b[2] }; });
    var KEY = "ft-pin", sid = box.getAttribute("data-sid"), all = +box.getAttribute("data-digits") || 4;
    var dots = box.querySelector(".lk-dots"), say = box.querySelector(".lk-say"), why = box.querySelector(".pin-why");
    var pin = "", busy = false, go = null;

    function big(method, address) {
        var to;
        try { to = new URL(address, location.href); } catch (e) { return null; }
        if (to.origin !== location.origin) return null;
        for (var i = 0; i < BIG.length; i++) if (BIG[i].methods.indexOf(method) > -1 && BIG[i].at.test(to.pathname)) return BIG[i];
        return null;
    }
    // Typed a moment ago in this tab. The server decides; this only saves asking twice.
    function fresh() {
        try { var s = JSON.parse(sessionStorage.getItem(KEY) || "null"); return !!s && s.sid === sid && s.until > Date.now(); } catch (e) { return false; }
    }
    function remember(seconds) {
        try { if (seconds > 15) sessionStorage.setItem(KEY, JSON.stringify({ sid: sid, until: Date.now() + (seconds - 10) * 1000 })); else sessionStorage.removeItem(KEY); } catch (e) { /* storage off: asked each time */ }
    }

    function paint() {
        var html = "";
        for (var i = 0; i < all; i++) html += "<i" + (i < pin.length ? ' class="is-in"' : "") + "></i>";
        dots.innerHTML = html;
    }
    function tell(text, bad) {
        say.textContent = text || "";
        say.toggleAttribute("data-bad", !!bad);
        if (bad) { dots.classList.remove("is-wrong"); void dots.offsetWidth; dots.classList.add("is-wrong"); if (navigator.vibrate) { try { navigator.vibrate(120); } catch (e) { /* not allowed */ } } }
    }
    function ask(b, then) {
        if (box.open) return;
        go = then; pin = ""; busy = false; paint(); tell("");
        why.textContent = b.why;
        box.showModal();
        box.querySelector('[data-key="1"]').focus({ focusVisible: false });
    }
    function done(seconds) {
        var then = go;
        go = null; busy = false;
        remember(seconds);
        box.close();
        if (then) then();
    }
    function failed(text) { busy = false; pin = ""; paint(); tell(text, true); }
    function csrf() {
        var i = d.querySelector("input[name=csrfmiddlewaretoken]"), m = d.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : i ? i.value : "";
    }
    function send() {
        busy = true; tell(box.getAttribute("data-wait"));
        if (!navigator.onLine) return failed(box.getAttribute("data-nosignal"));
        fetch(box.getAttribute("data-url"), { method: "POST", body: new URLSearchParams({ pin: pin, next: location.pathname + location.search }), credentials: "same-origin",
            headers: { "X-CSRFToken": csrf(), "X-Requested-With": "XMLHttpRequest" } }).then(function (r) {
            if (!r.ok) { location.reload(); return; }                     // locked, or signed out meanwhile
            return r.json().then(function (a) {
                if (a.out) { location.href = a.out; return; }
                if (a.ok) done(a["for"] || 0); else failed(a.text);
            });
        }).catch(function () { failed(box.getAttribute("data-nosignal")); });
    }
    function key(k) {
        if (busy) return;
        if (k === "back") pin = pin.slice(0, -1);
        else if (pin.length < all) pin += k;
        paint();
        say.toggleAttribute("data-bad", false);
        say.textContent = pin ? box.getAttribute("data-count").replace("{n}", pin.length).replace("{all}", all) : "";
        if (pin.length === all) { busy = true; setTimeout(send, 60); }
    }
    box.addEventListener("click", function (e) {
        e.stopPropagation();
        var b = e.target.closest("[data-key]");
        if (b) key(b.getAttribute("data-key"));
        else if (e.target.closest("[data-pin-no]") || e.target === box) box.close();
    });
    box.addEventListener("keydown", function (e) {
        e.stopPropagation();                                              // no page shortcut while it's open
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        var bn = e.key.length === 1 ? "০১২৩৪৫৬৭৮৯".indexOf(e.key) : -1, k = bn > -1 ? String(bn) : e.key;
        if (/^[0-9]$/.test(k)) { e.preventDefault(); key(k); }
        else if (k === "Backspace") { e.preventDefault(); key("back"); }
    });
    box.addEventListener("close", function () { go = null; pin = ""; });
    var finger = box.querySelector("[data-pin-finger]");
    if (finger) finger.addEventListener("click", function () {
        if (!window.FTPass || busy) return;
        busy = true;
        FTPass.use("big").then(function (a) { done(a["for"] || 0); }, function (err) { busy = false; if (err && err.message) tell(err.message, true); });
    });

    // After "Delete this?" (partials/ask.html, which listens first) and before anything that sends or keeps the form.
    d.addEventListener("submit", function (e) {
        var form = e.target, button = e.submitter;
        if (!form.getAttribute || e.defaultPrevented) return;
        if (form.ftPin) { form.ftPin = false; return; }
        var method = ((button && button.getAttribute("formmethod")) || form.getAttribute("method") || "get").toUpperCase();
        var b = big(method, (button && button.getAttribute("formaction")) || form.getAttribute("action") || location.href);
        if (!b || fresh()) return;
        e.preventDefault(); e.stopImmediatePropagation();
        setTimeout(function () {                                          // the question before it closes first
            ask(b, function () {
                form.ftPin = true;
                if (form.hasAttribute("data-confirm") || (button && button.hasAttribute("data-confirm"))) form.ftAsked = true;
                form.requestSubmit(button || undefined);
                form.ftPin = false;                                       // it didn't go: a field to fill in
            });
        }, 0);
    }, true);
    d.addEventListener("click", function (e) {
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        var a = e.target.closest && e.target.closest("a[href]");
        if (!a) return;
        var b = big("GET", a.href);
        if (!b || fresh()) return;
        e.preventDefault(); e.stopImmediatePropagation();
        ask(b, function () { location.href = a.href; });
    }, true);
})();
