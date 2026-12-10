// QR session expiry countdown: elements carry data-qr-expires (ISO time).
// Server-side validation is authoritative; this only updates the display
// and reloads once the QR has expired so stale codes disappear.
'use strict';

(function () {
    var els = document.querySelectorAll('[data-qr-expires]');
    if (!els.length) { return; }

    function pad(n) { return (n < 10 ? '0' : '') + n; }

    function tick() {
        var now = Date.now();
        var anyExpired = false;
        els.forEach(function (el) {
            var target = Date.parse(el.getAttribute('data-qr-expires'));
            if (isNaN(target)) { return; }
            var remaining = Math.max(0, Math.floor((target - now) / 1000));
            if (remaining <= 0) {
                anyExpired = true;
                el.textContent = 'Expired';
                return;
            }
            var mins = Math.floor(remaining / 60);
            var secs = remaining % 60;
            el.textContent = pad(mins) + ':' + pad(secs);
        });
        if (anyExpired) {
            setTimeout(function () { window.location.reload(); }, 800);
        }
    }

    tick();
    setInterval(tick, 1000);
})();
