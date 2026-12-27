/* The quick lock on the page (server side: apps/accounts/quicklock.py, box: templates/partials/lock.html).
 *
 * After so many minutes without a touch the page covers itself where it is, so what was being typed is still there after the
 * PIN. The server locks at the same time by itself, so nothing depends on this file: it only makes it quicker and kinder.
 *
 * What the phone remembers (localStorage "ft-lock"): {sid: which sign-in, after: minutes, digits, seen: last touch, locked,
 * key: a check for the PIN with no signal, tries}. Every tab shares it. `key` is made slowly on purpose (PBKDF2); it only
 * opens pages already kept on this phone.
 */
(function () {
    "use strict";
    var d = document, root = d.documentElement, box = d.getElementById("ft-lock");
    if (!box || !box.showModal) return;
    var KEY = "ft-lock", PING = 40000, MOST_OFFLINE = 5;
    var sid = +root.getAttribute("data-lock-sid") || 0, after = +root.getAttribute("data-lock-after") || 0;
    var kept = !!d.querySelector('meta[name="ft-cached"]'), own = box.hasAttribute("data-page");
    var dots = box.querySelector(".lk-dots"), say = box.querySelector(".lk-say"), typed = box.querySelector(".lk-typed"), form = box.querySelector("form");
    var pin = "", busy = false, told = Date.now(), wrote = 0, before = null;

    function read() { try { return JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) { return null; } }
    function write(s) { try { localStorage.setItem(KEY, JSON.stringify(s)); } catch (e) { /* storage off: the server still locks */ } }
    function set(o) { var s = read(); if (s) write(Object.assign(s, o)); }

    var state = read();
    if (sid && !kept) {
        if (!state || sid > state.sid) state = { sid: sid, seen: Date.now(), locked: 0, tries: 0, key: state && state.user === root.getAttribute("data-user") ? state.key : null };
        state.user = root.getAttribute("data-user"); state.after = after; state.digits = +box.getAttribute("data-digits");
        if (own) state.locked = 1;
        write(state);
    }
    if (!read() && !own) return;                              // not on here

    /* ── Is it time? ─────────────────────────────────────────────────── */
    function due(s) {
        var away = Date.now() - s.seen;
        return !!s.locked || away > s.after * 60000 || away < -60000;      // the clock turned back counts as away
    }
    function check() {
        var s = read();
        if (!s) { if (!own) hide(); return; }
        if (due(s)) show(); else if (!own) hide();
    }
    function csrf() {
        var m = d.cookie.match(/(?:^|; )csrftoken=([^;]+)/), i = form.querySelector("[name=csrfmiddlewaretoken]");
        return m ? decodeURIComponent(m[1]) : i ? i.value : "";
    }
    function post(url, fields, more) {
        return fetch(url, Object.assign({ method: "POST", body: new URLSearchParams(fields || {}), credentials: "same-origin",
            headers: { "X-CSRFToken": csrf(), "X-Requested-With": "XMLHttpRequest" } }, more || {}));
    }
    // Someone is here: remembered on the phone, and told to the server now and then.
    function touch() {
        var now = Date.now();
        if (box.open || now - wrote < 3000) return;
        var s = read();
        if (!s) return;
        if (due(s)) return show();                            // the first touch after being away
        wrote = now;
        set({ seen: now });
        if (!kept && navigator.onLine && now - told > PING) {
            told = now;
            post(box.getAttribute("data-here")).then(function (r) { if (r.status === 423) lock(); }).catch(function () {});
        }
    }

    /* ── The box ─────────────────────────────────────────────────────── */
    function digits() { var s = read(); return (s && s.digits) || +box.getAttribute("data-digits") || 4; }
    function paint() {
        var n = digits(), html = "";
        for (var i = 0; i < n; i++) html += '<i' + (i < pin.length ? ' class="is-in"' : "") + "></i>";
        dots.innerHTML = html;
    }
    function tell(text, bad) {
        say.textContent = text || "";
        say.toggleAttribute("data-bad", !!bad);
        if (bad) { dots.classList.remove("is-wrong"); void dots.offsetWidth; dots.classList.add("is-wrong"); if (navigator.vibrate) { try { navigator.vibrate(120); } catch (e) { /* not allowed */ } } }
    }
    function show() {
        root.setAttribute("data-locked", "");
        if (box.open) return;
        before = d.activeElement;
        d.querySelectorAll("audio, video").forEach(function (m) { try { m.pause(); } catch (e) { /* nothing playing */ } });
        pin = ""; busy = false; paint();
        if (!own) tell("");
        box.showModal();
        box.focus();
        var s = read();
        if (s && !s.locked) { set({ locked: 1 }); if (!kept) post(box.getAttribute("data-now"), {}, { keepalive: true }).catch(function () {}); }
    }
    function hide() {
        root.removeAttribute("data-locked");
        if (!box.open) return;
        box.close();
        if (before && before.focus && before.isConnected) { try { before.focus({ preventScroll: true }); } catch (e) { /* gone */ } }
    }
    function lock() { var s = read(); if (s) { show(); } }
    function opened(offline) {
        set({ locked: 0, seen: Date.now(), tries: 0 });
        told = wrote = Date.now();
        if (window.FT && FT.hideAgain) FT.hideAgain();                       // "Start hidden": the amounts too
        if (own) location.replace(box.getAttribute("data-next") || "/");
        else hide();
        if (!offline && window.FT && FT.offlineSync) FT.offlineSync();        // what waited behind the lock goes now
    }

    /* ── The PIN ─────────────────────────────────────────────────────── */
    function hex(buf) { return Array.prototype.map.call(new Uint8Array(buf), function (b) { return ("0" + b.toString(16)).slice(-2); }).join(""); }
    function slow(value, salt) {
        var e = new TextEncoder();
        return crypto.subtle.importKey("raw", e.encode(value), "PBKDF2", false, ["deriveBits"]).then(function (k) {
            return crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: e.encode(salt), iterations: 300000 }, k, 256);
        }).then(hex);
    }
    function remember(value) {
        var now = read(), ver = root.getAttribute("data-lock-ver") || "";
        if (!window.crypto || !crypto.subtle || (now && now.key && now.key.ver === ver)) return Promise.resolve();      // made before, and the PIN is the same
        var salt = hex(crypto.getRandomValues(new Uint8Array(12)));
        return slow(value, salt).then(function (h) { set({ key: { salt: salt, hash: h, ver: ver } }); }).catch(function () {});
    }
    function offline(value) {
        var s = read(), key = s && s.key;
        if (!key || !window.crypto || !crypto.subtle) return failed(box.getAttribute("data-nosignal"));
        if ((s.tries || 0) >= MOST_OFFLINE) return failed(box.getAttribute("data-toomany"));
        set({ tries: (s.tries || 0) + 1 });
        return slow(value, key.salt).then(function (h) {
            if (h === key.hash && !own) opened(true);
            else failed(own ? box.getAttribute("data-nosignal") : box.getAttribute("data-wrong"));
        });
    }
    function failed(text) { busy = false; pin = ""; paint(); tell(text, true); }
    function send() {
        var value = pin;
        busy = true; tell(box.getAttribute("data-wait"));
        if (!navigator.onLine) return offline(value);
        post(box.getAttribute("data-open"), { pin: value, next: own ? box.getAttribute("data-next") : location.pathname + location.search }).then(function (r) {
            if (!r.ok) { location.reload(); return; }
            return r.json().then(function (a) {
                if (a.out) { location.href = a.out; return; }
                if (!a.ok) return failed(a.text);
                tell("");
                // the check for no signal is made before leaving the page, or it would be cut off
                return own ? remember(value).then(function () { opened(); }) : (opened(), remember(value));
            });
        }, function () { return offline(value); });
    }
    function key(k) {
        if (busy) return;
        if (k === "back") pin = pin.slice(0, -1);
        else if (pin.length < digits()) pin += k;
        paint();
        say.toggleAttribute("data-bad", false);
        say.textContent = pin ? box.getAttribute("data-count").replace("{n}", pin.length).replace("{all}", digits()) : "";
        if (pin.length === digits()) setTimeout(send, 60);
    }
    box.addEventListener("click", function (e) {
        var b = e.target.closest("[data-key]");
        if (b) key(b.getAttribute("data-key"));
    });
    box.addEventListener("keydown", function (e) {
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        var bn = "০১২৩৪৫৬৭৮৯".indexOf(e.key), k = bn > -1 && e.key.length === 1 ? String(bn) : e.key;
        if (/^[0-9]$/.test(k)) { e.preventDefault(); key(k); }
        else if (k === "Backspace") { e.preventDefault(); key("back"); }
        else if (k === "Enter" && !e.target.closest("button, a")) e.preventDefault();
        else if (k === "Escape") e.preventDefault();
        e.stopPropagation();
    });
    typed.addEventListener("input", function () { typed.value.split("").forEach(function (c) { var bn = "০১২৩৪৫৬৭৮৯".indexOf(c); if (bn > -1) c = String(bn); if (/\d/.test(c)) key(c); }); typed.value = ""; });
    form.addEventListener("submit", function (e) { e.preventDefault(); });
    box.addEventListener("cancel", function (e) { e.preventDefault(); });
    box.addEventListener("close", function () { if (root.hasAttribute("data-locked")) box.showModal(); });      // a second Esc closes any box: not this one
    var finger = box.querySelector("[data-lock-finger]");
    if (finger) finger.addEventListener("click", function () {
        if (!window.FTPass || busy) return;
        busy = true;
        FTPass.use("open").then(function () { busy = false; opened(); }, function (err) { busy = false; if (err && err.message) tell(err.message, true); });
    });

    /* ── When to look ────────────────────────────────────────────────── */
    ["pointerdown", "keydown", "touchmove", "wheel"].forEach(function (t) { d.addEventListener(t, function (e) { if (e.isTrusted) touch(); }, { passive: true, capture: true }); });
    d.addEventListener("visibilitychange", function () {
        root.toggleAttribute("data-away", d.hidden);           // the list of open apps shows a blank page, where the phone allows it
        if (!d.hidden) check();
    });
    window.addEventListener("pageshow", function (e) { root.removeAttribute("data-away"); if (e.persisted) check(); });
    window.addEventListener("storage", function (e) { if (e.key === KEY || e.key === null) check(); });
    d.addEventListener("htmx:responseError", function (e) { if (e.detail && e.detail.xhr && e.detail.xhr.status === 423) lock(); });
    d.addEventListener("submit", function (e) {               // "Lock now" in the menus
        if (!e.target.hasAttribute || !e.target.hasAttribute("data-lock-now")) return;
        e.preventDefault();
        var opener = d.querySelector("[x-data]");
        if (opener) opener.dispatchEvent(new CustomEvent("app-sheet-close", { bubbles: true }));
        lock();
    }, true);
    if (!own) setInterval(function () { if (!d.hidden) check(); }, 5000);
    if (own) { root.setAttribute("data-locked", ""); var first = say.textContent; show(); if (first) tell(first, true); }
    else check();
})();
