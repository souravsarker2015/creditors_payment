/* Fingerprint, face or screen lock (passkeys; server side: apps/accounts/passkeys.py).
 *
 * FTPass.use("login" | "open" | "fresh", fields) and FTPass.add() ask the server for its question, let the browser show its own
 * box, and send the answer back: a promise of the server's answer. Closing the box is a rejection with no message.
 * A button with data-passkey="login" (or "fresh", "add") does it all; data-passkey-only parts show only where the browser can.
 */
(function () {
    "use strict";
    var d = document, can = !!(window.PublicKeyCredential && navigator.credentials && window.isSecureContext);
    var ASK = "/accounts/passkey/ask/", DONE = "/accounts/passkey/done/";
    function bytes(s) {
        s = atob((s + "===".slice((s.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
        var out = new Uint8Array(s.length);
        for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
        return out;
    }
    function b64(buf) { return btoa(String.fromCharCode.apply(null, new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
    function csrf() {
        var i = d.querySelector("input[name=csrfmiddlewaretoken]"), m = d.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : i ? i.value : "";
    }
    function post(url, fields) {
        return fetch(url, { method: "POST", body: new URLSearchParams(fields), credentials: "same-origin", headers: { "X-CSRFToken": csrf(), "X-Requested-With": "XMLHttpRequest" } })
            .then(function (r) { return r.json().catch(function () { return {}; }).then(function (a) { a.status = r.status; return a; }); });
    }
    function list(l) { return (l || []).map(function (c) { return Object.assign({}, c, { id: bytes(c.id) }); }); }
    // The browser's own way to read and write these is newer than some phones, so both are done by hand.
    function pack(c) {
        var r = c.response, out = { id: c.id, rawId: b64(c.rawId), type: c.type, clientExtensionResults: {}, response: { clientDataJSON: b64(r.clientDataJSON) } };
        if (c.authenticatorAttachment) out.authenticatorAttachment = c.authenticatorAttachment;
        if (r.attestationObject) out.response.attestationObject = b64(r.attestationObject);
        else {
            out.response.authenticatorData = b64(r.authenticatorData);
            out.response.signature = b64(r.signature);
            if (r.userHandle) out.response.userHandle = b64(r.userHandle);
        }
        return out;
    }
    function run(purpose, fields) {
        var site = "";
        return post(ASK, { "for": purpose }).then(function (a) {
            if (a.go) { location.href = a.go; return new Promise(function () {}); }
            if (!a.ok) throw new Error(a.text || "");
            var o = a.options.publicKey;
            o.challenge = bytes(o.challenge);
            if (purpose === "add") { site = o.rp.id; o.user.id = bytes(o.user.id); o.excludeCredentials = list(o.excludeCredentials); return navigator.credentials.create({ publicKey: o }); }
            site = o.rpId; o.allowCredentials = list(o.allowCredentials);
            return navigator.credentials.get({ publicKey: o });
        }).then(function (c) {
            return post(DONE, Object.assign({ "for": purpose, answer: JSON.stringify(pack(c)) }, fields || {})).then(function (a) {
                if (a.status === 404 && purpose === "login" && PublicKeyCredential.signalUnknownCredential) {      // removed here: the phone can forget it too
                    try { PublicKeyCredential.signalUnknownCredential({ rpId: site, credentialId: c.id }).catch(function () {}); } catch (e) { /* older browser */ }
                }
                if (!a.ok) throw new Error(a.text || "");
                return a;
            });
        }, function (e) {
            if (e && (e.name === "NotAllowedError" || e.name === "AbortError")) throw new Error("");                // they closed it
            if (e && e.name === "InvalidStateError") throw new Error(words("have"));
            throw e;
        });
    }
    function words(k) { var el = d.querySelector("[data-passkey-" + k + "]"); return el ? el.getAttribute("data-passkey-" + k) : ""; }

    window.FTPass = { can: can, use: run, add: function () { return run("add"); } };
    if (!can) return;
    d.querySelectorAll("[data-passkey-only]").forEach(function (el) { el.hidden = false; });
    d.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-passkey]");
        if (!b || b.disabled) return;
        e.preventDefault();
        var fields = {}, next = d.querySelector("form input[name=next]"), keep = d.querySelector("input[name=remember_me]"), out = d.querySelector("[data-passkey-say]");
        if (next) fields.next = next.value;
        if (keep && keep.checked) fields.remember = "1";
        b.disabled = true;
        if (out) out.textContent = "";
        run(b.getAttribute("data-passkey"), fields).then(function (a) {
            if (a.go === undefined) { location.reload(); return; }
            var to = new URL(a.go, location.href);
            var same = to.pathname === location.pathname;
            location.href = to.href;
            if (same) location.reload();
        }).catch(function (err) { b.disabled = false; if (out && err && err.message) out.textContent = err.message; });
    });
    // The passkeys this account still has, for the phone's password manager to drop the ones removed here.
    var still = d.querySelector("[data-passkeys-all]");
    if (still && PublicKeyCredential.signalAllAcceptedCredentials) {
        try { PublicKeyCredential.signalAllAcceptedCredentials({ rpId: still.getAttribute("data-site"), userId: still.getAttribute("data-user-id"),
            allAcceptedCredentialIds: JSON.parse(still.getAttribute("data-passkeys-all")) }).catch(function () {}); } catch (e) { /* older browser */ }
    }
})();
