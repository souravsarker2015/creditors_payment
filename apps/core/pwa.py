"""Installable-app (PWA) plumbing: manifest, service worker, offline page.

The service worker is served from the site root (/sw.js) so its scope
covers every page. Pages always come from the network first; only when
that fails (or takes too long) is a kept copy or the offline page shown.
Static files (CSS/JS/icons, and the CDN libraries) are cached so the app
opens quickly.

Works without internet (apps/core/offline.py): pages marked X-FT-Offline are
also kept on the phone. With no signal you see the kept copy (marked, with a
banner), and a form that can't be sent is kept in the phone's outbox and sent
by static/js/offline.js when the signal is back.
"""
import json
import os

from django.contrib.staticfiles import finders
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import cache_control

from . import launcher
from .templatetags.ui import asset


def manifest_view(request):
    icons = [
        {"src": static("img/icons/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": static("img/icons/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": static("img/icons/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ]
    data = {
        "name": "FinTrack",
        "short_name": "FinTrack",
        "description": _("Loans, dues, income, spending and household bazar in one place."),
        "lang": request.LANGUAGE_CODE,
        "start_url": reverse("home") + "?source=app",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f7f6f1",
        "theme_color": "#16241f",
        "icons": icons,
        # A long press on the app's icon: the person's own choice (All shortcuts → apps/core/launcher.py)
        "shortcuts": launcher.manifest_shortcuts(request, icons[:1]),
        # Shared from another app: a bank's SMS or statement PDF → the card; a link or text → Productivity (core/share.py). A POST,
        # so what was shared is never in an address.
        "share_target": {"action": reverse("share_in"), "method": "POST", "enctype": "multipart/form-data",
                         "params": {"title": "title", "text": "text", "url": "url",
                                    "files": [{"name": "file", "accept": ["application/pdf", ".pdf"]}]}},
    }
    return JsonResponse(data, content_type="application/manifest+json", json_dumps_params={"ensure_ascii": False})


def _version():
    """Changes whenever a precached file changes, so phones pick up updates."""
    stamps = [os.path.getmtime(f) for f in (finders.find("css/app.css"), finders.find("js/charts.js"), finders.find("js/offline.js"), finders.find("js/lock.js"), finders.find("js/pickers.js"), __file__) if f]
    return str(int(max(stamps)))


@cache_control(no_cache=True, max_age=0)
def service_worker_view(request):
    config = {
        "version": _version(),
        "offline": reverse("offline"),
        "icon": static("img/icons/icon-192.png"),
        "precache": [reverse("offline"), asset("css/app.css"), asset("css/tailwind.css"), asset("js/pickers.js"), asset("js/offline.js"), asset("js/lock.js"), static("img/icons/icon-192.png")],
    }
    script = "const CONFIG = " + json.dumps(config) + ";\n" + SW_BODY
    response = HttpResponse(script, content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    return response


def offline_view(request):
    return render(request, "offline.html")


SW_BODY = r"""
const CACHE = "fintrack-" + CONFIG.version;        // app files: replaced with each update
const PAGES = "ftpages-v3";                        // pages you opened, kept for when there's no signal
// v1 could hold a page under the wrong address (see remember), v2 has no quick lock on its pages: dropped once, refilled as pages are opened.
const OLD_PAGES = ["ftpages-v1", "ftpages-v2"];
const MAX_PAGES = 500;
const CDN = ["cdn.jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(CONFIG.precache)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => (k.startsWith("fintrack-") && k !== CACHE) || OLD_PAGES.includes(k)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

/* ── The phone's outbox (IndexedDB), shared with static/js/offline.js ── */
function db() {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open("fintrack-offline", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("outbox", { keyPath: "key" });
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
}
async function keep(entry) {
  const d = await db();
  await new Promise((resolve, reject) => {
    const tx = d.transaction("outbox", "readwrite");
    tx.objectStore("outbox").put(entry);
    tx.oncomplete = resolve; tx.onerror = () => reject(tx.error);
  });
  d.close();
}

/* ── Pages ── */
// A search list (htmx) is kept apart from the full page at the same address.
function keyOf(req) {
  const url = req.url.split("#")[0];
  return req.headers.get("HX-Request") ? url + (url.includes("?") ? "&" : "?") + "__ft_list=1" : url;
}

async function remember(req, res, era = signedOut) {
  if (!res || res.status !== 200 || res.headers.get("X-FT-Offline") !== "1") return;
  // Sent somewhere else (signed out, no access yet…): that page isn't this address's — keeping it
  // would show, say, the personal home page for /work/ the next time the network is slow.
  if (res.redirected) return;
  const headers = new Headers(res.headers);
  headers.set("X-FT-Saved-At", String(Date.now()));
  const copy = new Response(await res.clone().blob(), { status: 200, headers });
  if (era !== signedOut) return;
  const cache = await caches.open(PAGES);
  const url = keyOf(req);
  await cache.delete(url);           // re-adding moves it to the end: the list stays newest-last
  await cache.put(url, copy);
  const keys = await cache.keys();
  for (const old of keys.slice(0, Math.max(0, keys.length - MAX_PAGES))) await cache.delete(old);
}

async function savedCopy(req) {
  const cache = await caches.open(PAGES);
  const url = req.url.split("#")[0];
  let hit = (await cache.match(url)) || (await cache.match(url.split("?")[0]));
  if (!hit) {
    // Same page with other filters: better than nothing (never a search list).
    const keys = await cache.keys(url, { ignoreSearch: true });
    const other = keys.reverse().find((k) => !k.url.includes("__ft_list=1"));
    if (other) hit = await cache.match(other);
  }
  if (!hit) return null;
  // Tell the page it's a kept copy (banner, no reload loop, today's date in forms).
  const html = await hit.text();
  const meta = '<meta name="ft-cached" content="' + (hit.headers.get("X-FT-Saved-At") || "") + '">';
  const body = html.replace(/<head([^>]*)>/i, (m) => m + meta);
  return new Response(body, { status: 200, headers: { "Content-Type": "text/html; charset=utf-8" } });
}

// "You're offline", in the language last used (kept with the pages), else the one from install.
async function offlineScreen() {
  return (await (await caches.open(PAGES)).match(new URL(CONFIG.offline, self.location.origin).href)) || caches.match(CONFIG.offline);
}

function wait(ms) { return new Promise((resolve) => setTimeout(() => resolve(null), ms)); }

async function page(event) {
  const req = event.request, era = signedOut;
  opened = Date.now();
  const network = fetch(req);
  event.waitUntil(network.then((res) => remember(req, res.clone(), era)).catch(() => {}));
  // A download (?export=…) is never answered with the page it was asked from.
  const kept = new URL(req.url).searchParams.has("export") ? null : await savedCopy(req);
  if (!kept) return network.catch(offlineScreen);
  // Weak signal: don't keep someone waiting when a copy is on the phone.
  const quick = await Promise.race([network.catch(() => null), wait(7000)]);
  return quick || kept;
}

/* ── Saving with no signal ── */
async function save(event) {
  const req = event.request;
  const copy = req.clone();
  const sent = fetch(req);
  const res = await Promise.race([sent.catch(() => null), wait(25000)]);
  if (res) return res;
  let form;
  try { form = await copy.formData(); } catch (e) { form = null; }
  if (!form || !form.get("_ft_key")) {
    return sent.catch(offlineScreen);
  }
  const fields = [];
  for (const [name, value] of form.entries()) fields.push([name, value]);
  const pageUrl = form.get("_ft_page") || req.referrer || "/";
  await keep({
    key: form.get("_ft_key"), user: form.get("_ft_user") || "", label: form.get("_ft_label") || "",
    url: req.url, page: pageUrl, fields, created: Date.now(), status: "waiting", tries: 0,
  });
  const back = new URL(pageUrl, self.location.origin);
  back.hash = "ft-saved";
  return Response.redirect(back.href, 303);
}

// With no signal, a page kept before the app was updated asks for its old CSS and JS: the new one of the same name.
async function sameFile(cache, url) {
  const name = (path) => path.replace(/\.[0-9a-f]{8,}(?=\.\w+$)/, "");
  for (const k of await cache.keys()) {
    const other = new URL(k.url);
    if (other.origin === url.origin && name(other.pathname) === name(url.pathname)) return cache.match(k);
  }
  return null;
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);

  if (req.mode === "navigate" && url.origin === self.location.origin) {
    if (req.method === "POST") { event.respondWith(save(event)); return; }
    if (req.method === "GET") { event.respondWith(page(event)); return; }
  }
  if (req.method !== "GET") return;

  // A search or filter list (htmx): the network, or the same list from before when there's no signal.
  if (url.origin === self.location.origin && req.headers.get("HX-Request")) {
    event.respondWith((async () => {
      try {
        const res = await fetch(req);
        event.waitUntil(remember(req, res.clone()));
        return res;
      } catch (e) {
        const hit = await (await caches.open(PAGES)).match(keyOf(req));
        if (hit) return hit;
        throw e;
      }
    })());
    return;
  }

  // Asked for by a page that wants a copy of another page on the phone (exam notes: the review page holds every
  // question of a subject): the network, and what's kept when there's no signal.
  if (url.origin === self.location.origin && req.headers.get("X-FT-Keep")) {
    event.respondWith((async () => {
      try {
        const res = await fetch(req);
        event.waitUntil(remember(req, res.clone()));
        return res;
      } catch (e) {
        return (await savedCopy(req)) || Response.error();
      }
    })());
    return;
  }

  // Static files and CDN libraries: serve from cache, refresh in the background.
  const isStatic = url.origin === self.location.origin && url.pathname.startsWith("/static/");
  if (isStatic || CDN.includes(url.hostname)) {
    event.respondWith(
      caches.open(CACHE).then(async (cache) => {
        const cached = await cache.match(req);
        const network = fetch(req)
          .then((res) => { if (res && (res.ok || res.type === "opaque")) cache.put(req, res.clone()); return res; })
          .catch(async () => cached || (await sameFile(cache, url)) || Response.error());
        return cached || network;
      })
    );
  }
});

/* ── Messages from the page ── */
/* ── Notifications: pushed by the background worker with the app closed (notifications/push.py) ── */
self.addEventListener("push", (event) => {
  let n = {};
  try { n = event.data.json(); } catch (e) { /* nothing readable: the plain words below */ }
  event.waitUntil(Promise.all([
    self.registration.showNotification(n.title || "FinTrack", {
      body: n.body || "", tag: n.tag || undefined, data: { url: n.url || "/" }, icon: CONFIG.icon, badge: CONFIG.icon,
      requireInteraction: !!n.urgent, renotify: !!(n.tag && n.urgent),
    }),
    "setAppBadge" in self.navigator && n.unread ? self.navigator.setAppBadge(n.unread).catch(() => {}) : null,
  ]));
});

/* A tap opens the page (also for Productivity: focus ends, reminders) */
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL((event.notification.data && event.notification.data.url) || "/work/", self.location.origin).href;
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of open) {
      if (c.url === target && "focus" in c) return c.focus();
    }
    const any = open.find((c) => c.url.startsWith(self.location.origin) && "navigate" in c);
    if (any) { await any.navigate(target); return any.focus(); }
    return self.clients.openWindow(target);
  })());
});

/* ── Keeping pages ready, so they open at the pond with no signal ── */
let round = null;          // the round that's running: {stop, ended}
let signedOut = 0;         // counts sign-outs: a page asked for before one is never kept after it
let opened = 0;            // when someone last opened a page: theirs goes first

// Is the kept copy good enough to leave alone? In the language that's on, and kept less than msg.fresh ago;
// for "Save everything now" also from after the last change made on this phone (msg.rev).
function stillFresh(kept, msg) {
  if (!kept) return false;
  if (msg.lang && kept.headers.get("Content-Language") !== msg.lang) return false;
  if (msg.asked && kept.headers.get("X-FT-Rev") !== (msg.rev || "")) return false;
  return Date.now() - Number(kept.headers.get("X-FT-Saved-At") || 0) < (msg.fresh || 0);
}

async function warm(msg, mine) {
  const urls = [...new Set((msg.urls || []).map((u) => new URL(u, self.location.origin).href))], cache = await caches.open(PAGES);
  const assets = new Set(), era = signedOut;
  let ok = 0, done = 0, stopped = false;
  // To every open page, not only the one that asked: it may be gone by now, and the next must know that it's done.
  const tell = async (type) => {
    for (const c of await self.clients.matchAll({ type: "window" })) c.postMessage({ type, ok, done, total: urls.length, tag: msg.tag || "", note: msg.note || null });
  };
  for (const u of urls) {
    if (mine.stop) { stopped = true; break; }
    done++;
    if (stillFresh(await cache.match(u), msg)) { ok++; continue; }
    while (!msg.asked && Date.now() - opened < 1500 && !mine.stop) await wait(300);
    const began = Date.now();
    try {
      const req = new Request(u, { credentials: "same-origin", headers: { "X-FT-Warm": "1" }, priority: "low" });
      const res = await fetch(req);
      if (era !== signedOut) { stopped = true; break; }
      if (res.status === 200 && res.headers.get("X-FT-Offline") === "1") {
        const html = await res.clone().text();
        await remember(req, res); ok++;
        // The page's own scripts and styles (a chart, the calendar…) must be on the phone too.
        for (const m of html.matchAll(/<(?:script[^>]+src|link[^>]+href)="([^"]+\.(?:js|css)[^"]*)"/g)) assets.add(new URL(m[1].replace(/&amp;/g, "&"), self.location.origin).href);
      }
    } catch (e) { stopped = true; break; }        // signal gone: stop, try again another time
    if (done % 5 === 0) await tell("warm-progress");
    await wait(Math.min(Math.max(120, Date.now() - began), 1500));      // a busy server or a weak connection gets as long a rest
  }
  if (!stopped) {
    const files = await caches.open(CACHE);
    for (const href of assets) {
      const u = new URL(href);
      if (u.origin !== self.location.origin && !CDN.includes(u.hostname)) continue;
      if (await files.match(href)) continue;
      try {
        const res = await fetch(href, u.origin === self.location.origin ? { priority: "low" } : { mode: "cors", credentials: "omit", priority: "low" });
        if (res.ok) await files.put(href, res);
      } catch (e) { /* tried again next time */ }
    }
  }
  await tell(stopped ? "warm-stopped" : "warmed");
}

self.addEventListener("message", (event) => {
  const msg = event.data || {};
  if (msg.type === "warm") {
    // One round at a time, however many pages and windows ask. Someone's own "Save everything now" takes the place of
    // a round that runs by itself: what that one just kept is fresh, so it isn't fetched again.
    if (round && !msg.asked) { event.source?.postMessage({ type: "warm-busy", tag: msg.tag || "" }); return; }
    if (round) round.stop = true;
    const mine = { stop: false }, before = round ? round.ended : null;
    round = mine;
    mine.ended = Promise.resolve(before).then(() => warm(msg, mine)).catch(() => {}).then(() => { if (round === mine) round = null; });
    event.waitUntil(mine.ended);
  } else if (msg.type === "forget") {
    // Signed out: pages with someone's figures don't stay on the phone, and no more of their news comes to it.
    if (round) round.stop = true;
    signedOut++;
    event.waitUntil(Promise.all([
      caches.delete(PAGES),
      msg.out ? self.registration.pushManager?.getSubscription().then((s) => s && s.unsubscribe()).catch(() => {}) : null,
    ]));
  }
});
"""


def favicon_view(request):
    """Browsers ask for /favicon.ico on their own: the app's icon, not a missing page (which would count against
    the visitor — core/ratelimit.py)."""
    from django.http import HttpResponsePermanentRedirect

    return HttpResponsePermanentRedirect(static("img/icons/icon-192.png"))


def robots_view(request):
    """A private money app: search engines keep out."""
    from django.http import HttpResponse

    return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")
