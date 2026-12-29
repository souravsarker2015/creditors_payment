/* The bell in the top bar (apps/notifications, templates/partials/bell.html + notifications/_popover.html).

   - Opening it (a tap, or Alt+B) fetches the newest few into the drop-down: a panel under the bell on a computer,
     a sheet from the bottom on a phone (the calendar's CSS).
   - While a page is open and in front, the unread number is asked again every few seconds (the admin's choice,
     data-poll; 0: only when a page opens) and when the tab comes back to the front.
   - "Show them on this device too" (Notifications page, kept per device): with the background worker, the browser
     signs up for push (notifications/push.py) and they come with FinTrack closed too. Without it, a new one pops up
     while FinTrack is open. A tap opens it. The installed app's icon shows the number.
   Nothing here is needed: without JavaScript the bell is a link to the Notifications page's own controls. */
(function () {
  "use strict";
  var d = document, dlg, opener = null, timer = null, lastAsk = 0, busy = false;
  var LAST = "ft-bell-last", DEVICE = "ft-bell-device";

  function box() { return dlg || (dlg = d.getElementById("ntf")); }
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { /* storage off */ } return null; }
  function csrf() {
    var m = d.cookie.match(/csrftoken=([^;]+)/), input = d.querySelector("input[name=csrfmiddlewaretoken]");
    return m ? m[1] : (input ? input.value : "");
  }

  // urgent: how many of them need you; the number is red only then (left out: as it was)
  function show(n, urgent) {
    n = Math.max(0, n | 0);
    d.querySelectorAll("[data-bell-count]").forEach(function (b) { if (urgent !== undefined && urgent !== null) b.toggleAttribute("data-calm", !+urgent); b.textContent = n > 99 ? "99+" : String(n); b.hidden = !n; });
    d.querySelectorAll("[data-bell-pill]").forEach(function (b) { b.textContent = (b.getAttribute("data-text") || "{n}").replace("{n}", n); b.hidden = !n; });
    d.querySelectorAll("[data-bell-read-all]").forEach(function (b) { b.hidden = !n; });
    if (navigator.setAppBadge) { try { (n ? navigator.setAppBadge(n) : navigator.clearAppBadge()).catch(function () {}); } catch (e) { /* not an installed app */ } }
  }

  var PUSH = "ft-bell-push";                                    // the site key this device signed up with ("" = pop-ups only)
  var canPush = "PushManager" in window && "serviceWorker" in navigator;
  function pushed() { return !!store(PUSH); }                   // the worker tells this device: the page needn't

  function bytes(key) {
    var s = atob((key + "===".slice((key.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/")), out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  function b64(buf) { return btoa(String.fromCharCode.apply(null, new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
  function tell(fields) {
    var body = new URLSearchParams(fields);
    return fetch(box().getAttribute("data-push"), { method: "POST", body: body, credentials: "same-origin", headers: { "X-CSRFToken": csrf(), "X-Requested-With": "XMLHttpRequest" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); });
  }

  // Sign this device up with the site's key (again, if the key has changed), and tell the server.
  function subscribe(key) {
    return navigator.serviceWorker.ready.then(function (reg) {
      return reg.pushManager.getSubscription().then(function (sub) {
        if (sub && sub.options && sub.options.applicationServerKey && b64(sub.options.applicationServerKey) !== key) return sub.unsubscribe().then(function () { return null; });
        return sub;
      }).then(function (sub) { return sub || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(key) }); });
    }).then(function (sub) {
      return tell({ endpoint: sub.endpoint, p256dh: b64(sub.getKey("p256dh")), auth: b64(sub.getKey("auth")) });
    }).then(function () { store(PUSH, key); });
  }
  function unsubscribe() {
    store(PUSH, "");
    return navigator.serviceWorker.ready.then(function (reg) { return reg.pushManager.getSubscription(); }).then(function (sub) {
      if (!sub) return;
      return tell({ endpoint: sub.endpoint, off: "1" }).catch(function () {}).then(function () { return sub.unsubscribe(); });
    }).catch(function () {});
  }
  // Once a day: the browser may have changed its address, the site its key, or the server lost the device.
  function keepUp() {
    var key = box().getAttribute("data-push-key"), at = "ft-bell-push-at";
    if (!canPush || !key || !deviceOn() || store(PUSH) === "") return;
    if (store(PUSH) === key && Date.now() - (+store(at) || 0) < 86400000) return;
    store(at, String(Date.now()));
    subscribe(key).catch(function () {});
  }

  function deviceOn() { return "Notification" in window && Notification.permission === "granted" && store(DEVICE) === "1"; }

  function popUp(items) {
    if (!items.length || !deviceOn() || pushed()) return;
    var icon = (d.querySelector('link[rel="apple-touch-icon"]') || {}).href;
    var hide = window.FT && FT.hidden && FT.hidden() ? FT.mask : function (s) { return s; };      // the eye is shut: no amounts in a pop-up either
    items.slice(0, 3).forEach(function (n) {
      n = { id: n.id, title: hide(n.title || ""), body: hide(n.body || ""), open: n.open };
      var opts = { body: n.body || "", tag: "ntf-" + n.id, data: { url: n.open }, icon: icon };
      if (navigator.serviceWorker && navigator.serviceWorker.controller) {
        navigator.serviceWorker.ready.then(function (reg) { reg.showNotification(n.title, opts); }).catch(function () {});
      } else {
        try { var x = new Notification(n.title, opts); x.onclick = function () { location.href = n.open; }; } catch (e) { /* not allowed here */ }
      }
    });
  }

  // How many are unread now — and, for the pop-ups, which ones came in since the last look.
  function ask(force) {
    var el = box();
    if (!el || busy || (!force && Date.now() - lastAsk < 8000)) return;
    busy = true; lastAsk = Date.now();
    var after = store(LAST) || "";
    fetch(el.getAttribute("data-count") + (after ? "?after=" + encodeURIComponent(after) : ""), { credentials: "same-origin", headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        show(data.unread, data.urgent);
        if (data.latest) store(LAST, String(data.latest));
        if (after) popUp(data["new"] || []);              // the very first look only notes where we are
      })
      .catch(function () { /* no signal: try again later */ })
      .then(function () { busy = false; });
  }

  function place() {
    var el = box(), b = opener && opener.isConnected && opener.getClientRects().length ? opener : d.querySelector(".topbar .bell-trigger");
    el.style.top = el.style.right = el.style.maxHeight = "";
    if (matchMedia("(max-width: 639.98px)").matches || !b || !b.getClientRects().length) return;
    var r = b.getBoundingClientRect(), w = el.offsetWidth;
    el.style.right = Math.max(12, Math.min(innerWidth - r.right, innerWidth - w - 12)) + "px";
    el.style.top = (r.bottom + 8) + "px";
    el.style.maxHeight = (innerHeight - r.bottom - 20) + "px";
  }

  function load() {
    var el = box(), body = el.querySelector("[data-bell-body]");
    if (!body.firstElementChild) body.innerHTML = '<p class="ntf-loading">' + el.getAttribute("data-loading") + "</p>";
    fetch(el.getAttribute("data-panel"), { credentials: "same-origin", headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) {
        body.innerHTML = html;
        var u = body.querySelector("[data-bell-unread]");
        if (u) show(+u.getAttribute("data-bell-unread"), u.getAttribute("data-bell-urgent"));
      })
      .catch(function () { body.innerHTML = '<p class="ntf-loading is-bad">' + el.getAttribute("data-failed") + "</p>"; });
  }

  function readAll() {
    var el = box();
    fetch(el.getAttribute("data-read-all"), { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": csrf(), "X-Requested-With": "XMLHttpRequest" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) { if (data) { show(data.unread); load(); } })
      .catch(function () {});
  }

  function start() {
    var el = box();
    if (!el) return;
    el.addEventListener("toggle", function (e) { if (e.newState === "open") { place(); load(); } });
    el.addEventListener("click", function (e) { if (e.target.closest("[data-bell-read-all]")) readAll(); });
    var every = +el.getAttribute("data-poll") || 0;
    if (every > 0) timer = setInterval(function () { if (!d.hidden) ask(); }, every * 1000);
    d.addEventListener("visibilitychange", function () { if (!d.hidden && every > 0) ask(); });
    ask(true);
    keepUp();
  }

  d.addEventListener("click", function (e) {                    // the button it opened from, to sit under it
    var b = e.target.closest && e.target.closest('[popovertarget="ntf"]');
    if (b && !b.closest("#ntf")) opener = b;
  }, true);
  d.addEventListener("keydown", function (e) {                  // Alt+B opens and closes it from any page
    if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.code !== "KeyB") return;
    var el = box();
    if (!el) return;
    e.preventDefault();
    opener = null;
    try { el.togglePopover(); } catch (err) { /* old browser: the Notifications page */ location.href = el.querySelector(".ntf-foot a").href; }
  });

  // The Notifications page's "Show them on this device too".
  window.ntfDevice = function (key) {
    var ios = /iPhone|iPad|iPod/.test(navigator.userAgent), app = navigator.standalone || matchMedia("(display-mode: standalone)").matches;
    return {
      busy: false, failed: false, iphone: ios && !app,
      supported: "Notification" in window,
      state: "Notification" in window ? Notification.permission : "unsupported",
      on: deviceOn(),
      toggle: function () {
        var self = this;
        this.failed = false;
        if (this.on) { store(DEVICE, "0"); this.on = false; if (canPush) unsubscribe(); return; }
        var ask = Notification.permission === "default" ? Notification.requestPermission() : Promise.resolve(Notification.permission);
        Promise.resolve(ask).then(function (p) {
          self.state = p;
          if (p !== "granted") return;
          if (!key || !canPush) { store(DEVICE, "1"); self.on = true; return; }
          self.busy = true;
          return subscribe(key).then(function () { store(DEVICE, "1"); self.on = true; location.hash = "choose"; location.reload(); })
            .catch(function () { self.failed = true; }).then(function () { self.busy = false; });
        });
      }
    };
  };

  if (d.readyState === "loading") d.addEventListener("DOMContentLoaded", start); else start();
})();
