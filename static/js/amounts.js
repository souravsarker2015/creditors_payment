/* Hide amounts: ৳1,25,000 becomes ৳••• on every page, for when someone is beside you.
 *
 * Runs in <head>, before anything is drawn, so a hidden amount never flashes. It changes only the words on the page (and
 * tooltips); what you type, the calculator and what's sent to the server stay as they are. The page keeps the real words, so
 * showing them again is instant and works with no signal.
 *
 * Remembered on this device (localStorage "ft-hide"). With "Start hidden" on (Account & security, <html data-hide-start>)
 * every new visit starts hidden, and so does the page after the quick lock's PIN. Charts ask FT.hidden() when they draw.
 */
(function () {
    "use strict";
    var d = document, root = d.documentElement, me = d.currentScript;
    window.FT = window.FT || {};
    var KEY = "ft-hide", SHOWN = "ft-hide-shown";
    var MONEY = /([৳$]\s?)[\d০-৯](?:[\d০-৯,]*[\d০-৯])?(?:\.[\d০-৯]+)?(?:\s?(?:K|M|B|L|Cr)(?![A-Za-z]))?/g;
    var SKIP = "script, style, textarea, noscript, svg, code, [contenteditable]:not([contenteditable='false']), .katex, .calc, .amount-echo, [data-amt-show]", ATTRS = ["data-tip", "title", "aria-label"];
    var texts = new WeakMap(), attrs = new WeakMap(), on = false, eye = null;

    FT.hidden = function () { return on; };
    FT.mask = mask;                                                        // for words that leave the page (bell.js)
    if (!root.hasAttribute("data-user")) return;

    function get(store, k) { try { return store.getItem(k); } catch (e) { return null; } }
    function set(store, k, v) { try { if (v === null) store.removeItem(k); else store.setItem(k, v); } catch (e) { /* storage off: this page only */ } }
    function wanted() { return root.hasAttribute("data-hide-start") ? get(sessionStorage, SHOWN) !== "1" : get(localStorage, KEY) === "1"; }
    function mask(s) { return s.replace(MONEY, "$1•••"); }

    function text(n) {
        var kept = texts.get(n);
        if (kept && n.data === kept.masked) return;                        // our own change
        if (n.data.indexOf("৳") < 0 && n.data.indexOf("$") < 0) return;
        var p = n.parentElement;
        if (!p || p.closest(SKIP) || (p.tagName === "OPTION" && !p.hasAttribute("value"))) return;
        var masked = mask(n.data);
        if (masked === n.data) return;
        texts.set(n, { real: n.data, masked: masked });
        n.data = masked;
    }
    function attr(el, name) {
        var v = el.getAttribute(name), kept = attrs.get(el);
        if (!v || (kept && kept[name] && kept[name].masked === v) || el.closest(SKIP)) return;
        var masked = mask(v);
        if (masked === v) return;
        kept = kept || {}; kept[name] = { real: v, masked: masked };
        attrs.set(el, kept);
        el.setAttribute(name, masked);
    }
    function each(top, onText, onElement) {
        if (top.nodeType === 3) return onText(top);
        if (top.nodeType !== 1 && top.nodeType !== 9) return;
        if (top.nodeType === 1) onElement(top);
        var w = d.createTreeWalker(top, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT), n;
        while ((n = w.nextNode())) { if (n.nodeType === 3) onText(n); else onElement(n); }
    }
    function hide(top) { each(top, text, function (el) { for (var i = 0; i < ATTRS.length; i++) if (el.hasAttribute(ATTRS[i])) attr(el, ATTRS[i]); }); }
    function show(top) {
        each(top, function (n) { var k = texts.get(n); if (k && n.data === k.masked) n.data = k.real; texts.delete(n); }, function (el) {
            var k = attrs.get(el);
            if (!k) return;
            for (var name in k) if (el.getAttribute(name) === k[name].masked) el.setAttribute(name, k[name].real);
            attrs.delete(el);
        });
    }
    // What comes later too: the rest of the page as it loads, a search, a total worked out while typing.
    function watch() {
        eye = new MutationObserver(function (list) {
            list.forEach(function (m) {
                if (m.type === "childList") Array.prototype.forEach.call(m.addedNodes, hide);
                else if (m.type === "characterData") text(m.target);
                else attr(m.target, m.attributeName);
            });
        });
        eye.observe(root, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS });
    }
    function buttons() {
        d.querySelectorAll("[data-amt-toggle]").forEach(function (b) {
            var name = b.getAttribute(on ? "data-show" : "data-hide"), words = b.querySelector("[data-amt-words]");
            if (words) words.textContent = name;
            else b.setAttribute("aria-label", name);
            if (b.hasAttribute("data-tip")) b.setAttribute("data-tip", name);
        });
    }
    function apply(want) {
        if (want === on) return;
        on = want;
        root.toggleAttribute("data-amt-hidden", on);                       // the eye's look; charts draw again (charts.js)
        if (on) { hide(d); watch(); } else { eye.disconnect(); eye = null; show(d); }
        buttons();
    }
    FT.hideAmounts = function (want) {
        set(localStorage, KEY, want ? "1" : null);
        set(sessionStorage, SHOWN, want ? null : "1");
        apply(want);
    };
    FT.hideAgain = function () { if (root.hasAttribute("data-hide-start")) FT.hideAmounts(true); };      // after the quick lock

    function toggle() {
        FT.hideAmounts(!on);
        if (FT.toast) FT.toast(me.getAttribute(on ? "data-hidden" : "data-shown"));
    }
    apply(wanted());
    d.addEventListener("DOMContentLoaded", buttons);
    d.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-amt-toggle]");
        if (b) { e.preventDefault(); toggle(); }
    });
    d.addEventListener("keydown", function (e) {
        if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && e.code === "KeyM" && !e.repeat) { e.preventDefault(); toggle(); }
    });
    window.addEventListener("storage", function (e) { if ((e.key === KEY || e.key === null) && !root.hasAttribute("data-hide-start")) apply(wanted()); });
    window.addEventListener("pageshow", function (e) { if (e.persisted) apply(wanted()); });
})();
