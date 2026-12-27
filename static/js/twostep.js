/* Codes for two-step sign-in: a 6-digit box that sends itself, and the "Send again" countdown. Everything works without this file. */
(function () {
    "use strict";
    var BN = "০১২৩৪৫৬৭৮৯";
    function digits(text) {
        return text.replace(/[০-৯]/g, function (c) { return BN.indexOf(c); });
    }
    document.querySelectorAll("[data-otp-auto]").forEach(function (box) {
        var gone = false;
        box.addEventListener("input", function () {
            var text = digits(box.value);
            if (text !== box.value) box.value = text;
            // letters: a recovery code is being typed here, which only its button sends
            if (gone || !/^[\d\s-]*$/.test(text) || text.replace(/\D/g, "").length !== 6) return;
            var form = box.form;
            if (!form || !form.requestSubmit) return;
            var empty = [].some.call(form.elements, function (el) { return el.type === "password" && !el.value; });
            if (empty) return;
            gone = true;
            form.setAttribute("aria-busy", "true");
            form.requestSubmit();
        });
        window.addEventListener("pageshow", function () { gone = false; });
        if (box.closest(".has-error")) box.select();       // wrong: typing the next one replaces it
    });
    document.querySelectorAll("[data-wait]").forEach(function (btn) {
        var left = parseInt(btn.dataset.wait, 10) || 0, label = btn.querySelector("[data-wait-left]");
        if (!left) return;
        var end = Date.now() + left * 1000;
        btn.disabled = true;
        (function tick() {
            left = Math.ceil((end - Date.now()) / 1000);
            if (left <= 0) { btn.disabled = false; if (label) label.textContent = ""; return; }
            if (label) label.textContent = " (" + left + ")";
            setTimeout(tick, 500);
        })();
    });
})();
