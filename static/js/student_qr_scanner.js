// Student QR scanner (validate-only).
//
// The camera feed is decoded locally in the browser (html5-qrcode, with
// the native BarcodeDetector as fallback). Only the extracted token is
// sent to the Django backend for validation — no image ever leaves the
// device, and validation never creates an attendance record. The first
// decoded code locks the scanner, so repeated frames cannot produce
// repeated validation calls.
'use strict';

(function () {
    var app = document.getElementById('scannerApp');
    if (!app) { return; }
    var validateUrl = app.getAttribute('data-validate-url');
    var faceUrl = app.getAttribute('data-face-url');
    var finalizeUrl = app.getAttribute('data-finalize-url');
    var lastFaceImage = '';
    var faceCard = document.getElementById('faceCard');
    var faceVideo = document.getElementById('faceVideo');
    var facePlaceholder = document.getElementById('facePlaceholder');
    var faceStatusEl = document.getElementById('faceStatus');
    var startFaceBtn = document.getElementById('startFaceBtn');
    var captureFaceBtn = document.getElementById('captureFaceBtn');
    var faceCanvas = document.getElementById('faceCanvas');
    var faceStream = null;
    var faceRaf = null;
    var faceDetector = null;
    var identityCard = document.getElementById('identityCard');
    var identityUsnInput = document.getElementById('identityUsnInput');
    var identityStatusEl = document.getElementById('identityStatus');
    var verifyIdentityBtn = document.getElementById('verifyIdentityBtn');
    var lastUsn = (app.getAttribute('data-expected-usn') || '').trim();
    var csrfToken = document.getElementById('csrfToken').value;
    var startBtn = document.getElementById('startScanBtn');
    var stopBtn = document.getElementById('stopScanBtn');
    var statusEl = document.getElementById('scannerStatus');
    var resultEl = document.getElementById('scanResult');
    var placeholderEl = document.getElementById('scannerPlaceholder');
    var videoEl = document.getElementById('scannerVideo');
    var manualForm = document.getElementById('manualValidateForm');
    var manualInput = document.getElementById('manualTokenInput');
    var lastToken = '';

    var html5Scanner = null;
    var nativeStream = null;
    var nativeRaf = null;
    var scanning = false;
    var locked = false;

    function setStatus(message, level) {
        statusEl.textContent = message;
        statusEl.className = 'alert alert-' + (level || 'secondary');
    }

    function showResult(html, level) {
        resultEl.className = 'alert mt-3 alert-' + level;
        resultEl.innerHTML = html;
    }

    function extractToken(text) {
        var value = (text || '').trim();
        var marker = '/attendance/scan/';
        var idx = value.indexOf(marker);
        if (idx !== -1) {
            return value.slice(idx + marker.length).split('/')[0].split('?')[0].split('#')[0];
        }
        var parts = value.split(/\s+/);
        return parts.length ? parts[0] : '';
    }

    function setScanning(on) {
        scanning = on;
        startBtn.disabled = on;
        stopBtn.disabled = !on;
        placeholderEl.style.display = on ? 'none' : 'flex';
        if (on) { startBtn.textContent = 'Scanning…'; }
        else { startBtn.textContent = '📷 Start Scan'; }
    }

    async function stopScanner() {
        if (nativeRaf) { cancelAnimationFrame(nativeRaf); nativeRaf = null; }
        if (nativeStream) {
            nativeStream.getTracks().forEach(function (t) { t.stop(); });
            nativeStream = null;
            videoEl.classList.add('d-none');
            videoEl.srcObject = null;
        }
        if (html5Scanner) {
            try { await html5Scanner.stop(); } catch (e) { /* already stopped */ }
            try { await html5Scanner.clear(); } catch (e) { /* nothing to clear */ }
            html5Scanner = null;
        }
        setScanning(false);
    }

    function withTimeout(promise, ms) {
        var timedOut = false;
        var timeoutPromise = new Promise(function (_resolve, reject) {
            setTimeout(function () {
                timedOut = true;
                var err = new Error('Camera start timed out');
                err.__timeout = true;
                reject(err);
            }, ms);
        });
        promise.then(function (result) {
            if (timedOut && result && typeof result.getTracks === 'function') {
                result.getTracks().forEach(function (t) { t.stop(); });
            }
        }).catch(function () { /* surfaced via race */ });
        return Promise.race([promise, timeoutPromise]);
    }

    function friendlyCameraError(err) {
        if (err && err.__timeout) {
            return 'The camera did not respond within 12 seconds. Look for a permission prompt at the top of your browser (or the camera icon in the address bar) and click Allow, then tap Start again. If another app is using the webcam, close it first.';
        }
        var name = (err && err.name) || '';
        var errText = String((err && err.message) || err || '');
        if (/permission|denied|NotAllowed/i.test(errText) && name !== 'OverconstrainedError') {
            return 'Camera permission was denied. Click the camera/lock icon in your browser address bar, set Camera to Allow for this site, then tap Start Scan again.';
        }
        if (!window.isSecureContext) {
            return 'Camera access needs a secure page: open SmartAttend over HTTPS, or on this device via http://localhost.';
        }
        if (name === 'NotAllowedError' || name === 'SecurityError') {
            return 'Camera permission was denied. Allow camera access for this site, then tap Start Scan again.';
        }
        if (name === 'NotFoundError' || name === 'OverconstrainedError') {
            return 'No usable camera was found on this device. You can paste the QR link or token below instead.';
        }
        if (name === 'NotReadableError') {
            return 'Your webcam is in use by another app (video call, OBS, etc.). Close it and try again.';
        }
        return 'Could not start the camera. Check that no other app is using it, then try again — or paste the QR token below.';
    }

    // Face step: front camera -> one live frame -> server recognition.
    // The frame is sent once for comparison and is never stored.
    function setFaceStatus(message, level) {
        if (!faceStatusEl) { return; }
        faceStatusEl.textContent = message;
        faceStatusEl.className = 'alert alert-' + (level || 'secondary');
    }

    function _normalizeName(value) {
        return (value || '').trim().replace(/\s+/g, ' ').toLowerCase();
    }

    function refreshIdentityGate() {
        if (!verifyIdentityBtn || !identityUsnInput) { return; }
        var expectedUsn = (app.getAttribute('data-expected-usn') || '').trim().toUpperCase();
        if (expectedUsn) {
            // Logged-in: local confirmation against the account USN.
            verifyIdentityBtn.disabled =
                identityUsnInput.value.trim().toUpperCase() !== expectedUsn;
        } else {
            verifyIdentityBtn.disabled = !identityUsnInput.value.trim();
        }
    }

    function showIdentityStep(token) {
        lastToken = token;
        if (!identityCard) { showFaceCard(token); return; }
        identityCard.classList.remove('d-none');
        refreshIdentityGate();
        if (identityStatusEl) {
            identityStatusEl.textContent = 'QR verified. Enter your USN to continue.';
            identityStatusEl.className = 'alert alert-info mt-3 mb-0';
        }
        identityCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }

    async function verifyIdentity() {
        var typedUsn = identityUsnInput.value.trim();
        var expectedUsn = (app.getAttribute('data-expected-usn') || '').trim().toUpperCase();
        var setIdentityStatus = function (message, level) {
            if (!identityStatusEl) { return; }
            identityStatusEl.textContent = message;
            identityStatusEl.className = 'alert alert-' + level + ' mt-3 mb-0';
        };
        if (expectedUsn && typedUsn.toUpperCase() === expectedUsn) {
            lastUsn = expectedUsn;
            identityCard.classList.add('d-none');
            setStatus('Identity confirmed — now verify your face.', 'info');
            showFaceCard(lastToken);
            return;
        }
        setIdentityStatus('Verifying your USN…', 'info');
        try {
            var token = extractToken(lastToken);
            var response = await fetch(
                (app.getAttribute('data-scan-prefix') || '/attendance/scan/') +
                encodeURIComponent(token) + '/identify/', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: {
                        'Content-Type': 'application/x-www-form-urlencoded',
                        'X-CSRFToken': csrfToken
                    },
                    body: new URLSearchParams({ usn: typedUsn })
                });
            var data = {};
            try { data = await response.json(); } catch (e) { data = {}; }
            if (response.ok && data.identified) {
                lastUsn = data.usn;
                if (data.already_recorded) {
                    identityCard.classList.add('d-none');
                    setStatus('This session was already recorded for you — no duplicate was created.', 'warning');
                    showResult('<strong>Already recorded.</strong> You have an attendance record for this session.', 'warning');
                    return;
                }
                identityCard.classList.add('d-none');
                setStatus('Identity verified — now verify your face.', 'info');
                showFaceCard(lastToken);
            } else {
                setIdentityStatus(data.error || 'Student not found. Please check your USN.', 'danger');
            }
        } catch (err) {
            setIdentityStatus('Network error while verifying your details. Please retry.', 'danger');
        }
    }

    function showFaceCard(token) {
        lastToken = token;
        if (!faceCard) { return; }
        faceCard.classList.remove('d-none');
        startFaceBtn.disabled = false;
        setFaceStatus('QR + identity verified. Start the face check when ready.', 'info');
        faceCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }

    function stopFace() {
        if (faceRaf) { cancelAnimationFrame(faceRaf); faceRaf = null; }
        if (faceStream) {
            faceStream.getTracks().forEach(function (t) { t.stop(); });
            faceStream = null;
        }
        if (faceVideo) {
            faceVideo.classList.add('d-none');
            faceVideo.srcObject = null;
        }
        if (facePlaceholder) { facePlaceholder.style.display = 'flex'; }
        if (captureFaceBtn) { captureFaceBtn.disabled = true; }
        if (startFaceBtn && faceCard && !faceCard.classList.contains('d-none')) {
            startFaceBtn.disabled = false;
        }
    }

    function pollFace() {
        if (!faceDetector || !faceStream) { return; }
        faceDetector.detect(faceVideo)
            .then(function (faces) {
                var visible = faces.length > 0;
                captureFaceBtn.disabled = !visible;
                setFaceStatus(
                    visible ? 'Face visible — tap Capture & Verify.' : 'No face visible — look at the camera.',
                    visible ? 'success' : 'warning');
            })
            .catch(function () { /* frame not ready */ })
            .finally(function () {
                if (faceStream) { faceRaf = requestAnimationFrame(pollFace); }
            });
    }

    async function startFace() {
        setFaceStatus('Starting face camera…', 'info');
        try {
            if (!window.isSecureContext) {
                throw Object.assign(new Error('Insecure context'), { name: 'SecurityError' });
            }
            faceStream = await withTimeout(navigator.mediaDevices.getUserMedia({
                video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 } },
                audio: false
            }), 12000);
            faceVideo.srcObject = faceStream;
            faceVideo.classList.remove('d-none');
            facePlaceholder.style.display = 'none';
            await faceVideo.play();
            startFaceBtn.disabled = true;
            if ('FaceDetector' in window) {
                faceDetector = new FaceDetector({ fast: true, maxDetectedFaces: 1 });
                pollFace();
            } else {
                captureFaceBtn.disabled = false;
                setFaceStatus('Camera on — centre your face, then tap Capture & Verify. The server will check the photo.', 'info');
            }
        } catch (err) {
            stopFace();
            setFaceStatus(friendlyCameraError(err), 'danger');
        }
    }

    async function captureAndVerifyFace() {
        if (!faceStream || !lastToken) { return; }
        var w = faceVideo.videoWidth || 640;
        var h = faceVideo.videoHeight || 480;
        faceCanvas.width = w;
        faceCanvas.height = h;
        var ctx = faceCanvas.getContext('2d');
        ctx.translate(w, 0);
        ctx.scale(-1, 1); // match the mirrored registration captures
        ctx.drawImage(faceVideo, 0, 0, w, h);
        var dataUrl = faceCanvas.toDataURL('image/jpeg', 0.85);
        lastFaceImage = dataUrl; // retained for the final all-checks submission
        stopFace();
        setFaceStatus('Face captured — comparing with your registered face…', 'info');
        try {
            var response = await fetch(faceUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'X-CSRFToken': csrfToken
                },
                body: new URLSearchParams({ token: lastToken, usn: lastUsn, face_image: dataUrl })
            });
            var data = {};
            try { data = await response.json(); } catch (e) { data = {}; }
            if (response.ok && data.face_verified) {
                setFaceStatus('Face verified.', 'success');
                showResult(
                    '<strong>QR + Face verified.</strong> ' +
                    '<span class="small">Confirming attendance on the server…</span>',
                    'success');
                finalizeNow();
            } else if (data.already_recorded) {
                setFaceStatus('This session was already recorded for you — no duplicate was created.', 'warning');
            } else {
                setFaceStatus(data.error || 'Face verification failed. Please try again.', 'danger');
                showResult('<strong>Face check failed.</strong> ' + escapeHtml(data.error || 'Please try again.'), 'danger');
            }
        } catch (err) {
            setFaceStatus('Network error during face verification. Please retry the face check.', 'danger');
        }
    }

    // Final step: face verified above -> server re-verifies QR + USN +
    // face and marks PRESENT in one transaction.
    async function finalizeNow() {
        if (!lastFaceImage) {
            setFaceStatus('Face step must pass before final verification.', 'warning');
            return;
        }
        setFaceStatus('Face verified — confirming attendance on the server…', 'info');
        try {
            var response = await fetch(finalizeUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'X-CSRFToken': csrfToken
                },
                body: new URLSearchParams({
                    token: lastToken,
                    usn: lastUsn,
                    face_image: lastFaceImage
                })
            });
            var data = {};
            try { data = await response.json(); } catch (e) { data = {}; }
            if (response.ok && data.attendance_marked) {
                setFaceStatus('Attendance marked present.', 'success');
                showResult(
                    '<strong>Attendance marked PRESENT.</strong> ' +
                    escapeHtml(data.subject || '') +
                    '<br><span class="small">Confirmed on the server at ' +
                    escapeHtml(data.marked_at || '') + '.</span>',
                    'success');
            } else if (data.already_recorded) {
                setFaceStatus('This session was already recorded for you — no duplicate was created.', 'warning');
                showResult('<strong>Already recorded.</strong> Your attendance for this session stands.', 'warning');
            } else {
                setFaceStatus(data.error || 'Final verification failed. Please retry.', 'danger');
                showResult('<strong>Verification failed.</strong> ' + escapeHtml(data.error || 'Please retry.'), 'danger');
            }
        } catch (err) {
            setFaceStatus('Network error during final verification. Please retry.', 'danger');
        }
    }

    async function validateToken(rawText) {
        var token = extractToken(rawText);
        if (!token) {
            setStatus('No QR token could be read. Try again or paste the QR link below.', 'warning');
            return;
        }
        lastToken = token;
        setStatus('QR read — verifying with SmartAttend…', 'info');
        try {
            var response = await fetch(validateUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'X-CSRFToken': csrfToken
                },
                body: new URLSearchParams({ token: token, usn: lastUsn || '' })
            });
            var data = {};
            try { data = await response.json(); } catch (e) { data = {}; }

            if (response.ok && data.valid) {
                if (data.already_recorded) {
                    setStatus('This session was already recorded for you — no duplicate was created.', 'warning');
                    showResult('<strong>Already recorded.</strong> You have an attendance record for this session.', 'warning');
                } else {
                    setStatus('QR verified — confirm your identity to continue.', 'info');
                    showIdentityStep(token);
                }
            } else {
                var message = data.error || 'This QR code is invalid or has expired.';
                if (response.status === 403 && data.enrolled === false) {
                    message = 'QR verified for a class, but you are not enrolled in it.';
                }
                setStatus(message, 'danger');
                showResult('<strong>Could not verify QR.</strong> ' + escapeHtml(message), 'danger');
            }
        } catch (err) {
            setStatus('Network error while verifying the QR code. Check your connection and scan again.', 'danger');
        }
    }

    function escapeHtml(value) {
        var div = document.createElement('div');
        div.textContent = value == null ? '' : String(value);
        return div.innerHTML;
    }

    function onDecoded(text) {
        if (locked) { return; }
        locked = true; // first decode wins: stop camera, validate exactly once
        stopScanner().then(function () { validateToken(text); });
    }

    async function startBarcodeDetectorFallback() {
        var detector = new BarcodeDetector({ formats: ['qr_code'] });
        try {
            nativeStream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: { ideal: 'environment' } }, audio: false
            });
        } catch (e) {
            nativeStream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: 'user' }, audio: false
            });
        }
        videoEl.srcObject = nativeStream;
        videoEl.classList.remove('d-none');
        await videoEl.play();
        (function poll() {
            if (!scanning || locked) { return; }
            detector.detect(videoEl)
                .then(function (codes) { if (codes.length) { onDecoded(codes[0].rawValue); } })
                .catch(function () { /* frame not ready */ })
                .finally(function () { if (scanning && !locked) { nativeRaf = requestAnimationFrame(poll); } });
        })();
    }

    async function startScanner() {
        if (scanning || locked) { return; }
        resultEl.className = 'alert mt-3 d-none';
        setStatus('Starting camera…', 'info');
        setScanning(true);
        try {
            if (!window.isSecureContext) {
                throw Object.assign(new Error('Insecure context'), { name: 'SecurityError' });
            }
            if (window.Html5Qrcode) {
                html5Scanner = new Html5Qrcode('qrScannerViewport');
                var config = { fps: 10, qrbox: { width: 250, height: 250 } };
                try {
                    await withTimeout(html5Scanner.start(
                        { facingMode: 'environment' }, config, onDecoded, function () {}), 12000);
                } catch (firstError) {
                    try { await withTimeout(html5Scanner.clear(), 3000); } catch (e) { /* reset */ }
                    await withTimeout(html5Scanner.start(
                        { facingMode: 'user' }, config, onDecoded, function () {}), 12000);
                }
            } else if (window.BarcodeDetector && navigator.mediaDevices) {
                await startBarcodeDetectorFallback();
            } else {
                throw new Error('QR scanning is not supported in this browser. Please paste the QR token below or try another browser.');
            }
            setStatus('Camera on — point it at the QR code shown by your faculty.', 'info');
        } catch (err) {
            await stopScanner();
            locked = false;
            var message = (err && err.message && err.message.indexOf('not supported') !== -1)
                ? err.message : friendlyCameraError(err);
            setStatus(message, 'danger');
        }
    }

    startBtn.addEventListener('click', function () {
        locked = false;
        startScanner();
    });
    stopBtn.addEventListener('click', function () {
        locked = false;
        stopScanner().then(function () {
            setStatus('Camera stopped.', 'secondary');
        });
    });
    window.addEventListener('pagehide', function () { stopScanner(); stopFace(); });


    if (startFaceBtn) { startFaceBtn.addEventListener('click', startFace); }
    if (captureFaceBtn) { captureFaceBtn.addEventListener('click', captureAndVerifyFace); }

    if (identityUsnInput) {
        identityUsnInput.addEventListener('input', refreshIdentityGate);
    }
    if (verifyIdentityBtn) {
        verifyIdentityBtn.addEventListener('click', verifyIdentity);
    }

    // Deep link from the direct QR-scan page (?qr=<token>&usn=<usn>):
    // validate it through QR -> identity -> face -> finalize.
    var _initialParams = new URLSearchParams(window.location.search);
    var _initialQr = _initialParams.get('qr');
    var _initialUsn = _initialParams.get('usn');
    if (_initialUsn && identityUsnInput) {
        identityUsnInput.value = _initialUsn;
        lastUsn = _initialUsn;
    }
    if (_initialQr) {
        validateToken(_initialQr);
    }

    if (manualForm) {
        manualForm.addEventListener('submit', function (event) {
            event.preventDefault();
            validateToken(manualInput.value);
        });
    }
})();
