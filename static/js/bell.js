/* The bell in the top bar (apps/notifications, templates/partials/bell.html + notifications/_popover.html).

   - Opening it (a tap, or Alt+B) fetches the newest few into the drop-down: a panel under the bell on a computer,
     a sheet from the bottom on a phone (the calendar's CSS).
   - While a page is open and in front, the unread number is asked again every few seconds (the admin's choice,
     data-poll; 0: only when a page opens) and when the tab comes back to the front.
   - "Show them on this device too" (Notifications page, kept per device): a new one also pops up as a phone or
     computer notification while FinTrack is open; a tap opens it. The installed app's icon shows the number.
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

  function show(n) {
    n = Math.max(0, n | 0);
    d.querySelectorAll("[data-bell-count]").forEach(function (b) { b.textContent = n > 99 ? "99+" : String(n); b.hidden = !n; });
    d.querySelectorAll("[data-bell-pill]").forEach(function (b) { b.textContent = (b.getAttribute("data-text") || "{n}").replace("{n}", n); b.hidden = !n; });
    d.querySelectorAll("[data-bell-read-all]").forEach(function (b) { b.hidden = !n; });
    if (navigator.setAppBadge) { try { (n ? navigator.setAppBadge(n) : navigator.clearAppBadge()).catch(function () {}); } catch (e) { /* not an installed app */ } }
  }

  function deviceOn() { return "Notification" in window && Notification.permission === "granted" && store(DEVICE) === "1"; }

  function popUp(items) {
    if (!items.length || !deviceOn()) return;
    var icon = (d.querySelector('link[rel="apple-touch-icon"]') || {}).href;
    items.slice(0, 3).forEach(function (n) {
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
        show(data.unread);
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
        if (u) show(+u.getAttribute("data-bell-unread"));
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
  window.ntfDevice = function () {
    return {
      supported: "Notification" in window,
      state: "Notification" in window ? Notification.permission : "unsupported",
      on: deviceOn(),
      toggle: function () {
        var self = this;
        if (this.on) { store(DEVICE, "0"); this.on = false; return; }
        var ask = Notification.permission === "default" ? Notification.requestPermission() : Promise.resolve(Notification.permission);
        Promise.resolve(ask).then(function (p) {
          self.state = p;
          if (p === "granted") { store(DEVICE, "1"); self.on = true; }
        });
      }
    };
  };

  if (d.readyState === "loading") d.addEventListener("DOMContentLoaded", start); else start();
})();
