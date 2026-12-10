// Direct QR-link face capture: after scanning the faculty QR with the
// phone camera, the student confirms their USN, then their live face
// is POSTed to the recognition endpoint for that USN. The face match
// (not the typed USN) is what proves identity.
'use strict';

(function () {
    var app = document.getElementById('directCaptureApp');
    if (!app) { return; }
    var faceUrl = app.getAttribute('data-face-url');
    var token = app.getAttribute('data-token');
    var scannerUrl = app.getAttribute('data-scanner-url');
    var csrfToken = document.getElementById('directCsrf').value;

    var usnInput = document.getElementById('directUsnInput');
    var publicMode = app.getAttribute('data-mode') === 'public';
    var identifyUrl = app.getAttribute('data-identify-url');
    var currentUsn = (app.getAttribute('data-usn') || '').trim();
    var confirmBtn = document.getElementById('directConfirmNameBtn');
    var startBtn = document.getElementById('directStartFaceBtn');
    var captureBtn = document.getElementById('directCaptureFaceBtn');
    var video = document.getElementById('directFaceVideo');
    var canvas = document.getElementById('directFaceCanvas');
    var statusEl = document.getElementById('directFaceStatus');
    var finalizeUrl = app.getAttribute('data-finalize-url');
    var lastDirectFaceImage = '';
    var stream = null;

    function setStatus(message, level) {
        statusEl.textContent = message;
        statusEl.className = 'alert alert-' + (level || 'secondary');
    }
    function refreshNameGate() {
        if (publicMode) {
            confirmBtn.disabled = !(usnInput && usnInput.value.trim());
        } else {
            confirmBtn.disabled = !(
                usnInput && currentUsn &&
                usnInput.value.trim().toUpperCase() === currentUsn.toUpperCase());
        }
    }
    if (usnInput) { usnInput.addEventListener('input', refreshNameGate); }
    refreshNameGate();

    confirmBtn.addEventListener('click', async function () {
        if (publicMode) {
            setStatus('Verifying your USN…', 'info');
            try {
                var idResponse = await fetch(identifyUrl, {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: {
                        'Content-Type': 'application/x-www-form-urlencoded',
                        'X-CSRFToken': csrfToken
                    },
                    body: new URLSearchParams({ usn: usnInput.value.trim() })
                });
                var idData = {};
                try { idData = await idResponse.json(); } catch (e) { idData = {}; }
                if (!idResponse.ok || !idData.identified) {
                    setStatus(idData.error || 'Student not found. Please check your USN.', 'danger');
                    return;
                }
                currentUsn = idData.usn;
                if (idData.already_recorded) {
                    setStatus('This session was already recorded for you — no duplicate was created.', 'warning');
                    return;
                }
            } catch (err) {
                setStatus('Network error while verifying your USN. Please retry.', 'danger');
                return;
            }
        }
        startBtn.disabled = false;
        if (usnInput) { usnInput.disabled = true; }
        confirmBtn.disabled = true;
        setStatus('USN confirmed (' + currentUsn + '). Now start the face camera.', 'success');
        startBtn.focus();
    });

    startBtn.addEventListener('click', async function () {
        setStatus('Starting camera — allow access if your browser asks…', 'info');
        try {
            if (!window.isSecureContext) {
                throw Object.assign(new Error('Insecure context'), { name: 'SecurityError' });
            }
            var request = navigator.mediaDevices.getUserMedia({
                video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 } },
                audio: false
            });
            var timedOut = false;
            var streamPromise = request.then(function (s) {
                if (timedOut) { s.getTracks().forEach(function (t) { t.stop(); }); }
                return s;
            });
            stream = await Promise.race([
                streamPromise,
                new Promise(function (_resolve, reject) {
                    setTimeout(function () {
                        timedOut = true;
                        var e = new Error('Camera timed out');
                        e.__timeout = true;
                        reject(e);
                    }, 12000);
                })
            ]);
            video.srcObject = stream;
            video.classList.remove('d-none');
            await video.play();
            startBtn.disabled = true;
            captureBtn.disabled = false;
            setStatus('Camera on — centre your face, then tap Capture & Verify.', 'info');
        } catch (err) {
            var message = 'Camera could not start.';
            if (err && err.__timeout) {
                message = 'The camera did not respond within 12 seconds. Look for a permission prompt, allow access, then try again.';
            } else if (err && (err.name === 'NotAllowedError' || err.name === 'SecurityError')) {
                message = 'Camera access was denied. Click the camera/lock icon in your browser address bar, set Camera to Allow, then try again.';
            } else if (err && (err.name === 'NotFoundError' || err.name === 'OverconstrainedError')) {
                message = 'No webcam was found on this device.';
            } else if (err && err.name === 'NotReadableError') {
                message = 'Your webcam is in use by another app. Close it and try again.';
            }
            setStatus(message, 'danger');
        }
    });

    captureBtn.addEventListener('click', async function () {
        if (!stream) { return; }
        var w = video.videoWidth || 640;
        var h = video.videoHeight || 480;
        canvas.width = w;
        canvas.height = h;
        var ctx = canvas.getContext('2d');
        ctx.translate(w, 0);
        ctx.scale(-1, 1);
        ctx.drawImage(video, 0, 0, w, h);
        var dataUrl = canvas.toDataURL('image/jpeg', 0.85);
        lastDirectFaceImage = dataUrl;
        stream.getTracks().forEach(function (t) { t.stop(); });
        stream = null;
        captureBtn.disabled = true;
        setStatus('Face captured — comparing with your registered face…', 'info');
        try {
            var response = await fetch(faceUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'X-CSRFToken': csrfToken
                },
                body: new URLSearchParams({ token: token, usn: currentUsn, face_image: dataUrl })
            });
            var data = {};
            try { data = await response.json(); } catch (e) { data = {}; }
            if (response.ok && data.face_verified) {
                setStatus('Face verified for USN ' + currentUsn + ' — confirming attendance…', 'success');
                await finalizeDirect();
            } else {
                setStatus(data.error || 'Face verification failed. Please retry.', 'danger');
                startBtn.disabled = false;
            }
        } catch (err) {
            setStatus('Network error during face verification. Please retry.', 'danger');
            startBtn.disabled = false;
        }
    });

    async function finalizeDirect() {
        try {
            var response = await fetch(finalizeUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'X-CSRFToken': csrfToken
                },
                body: new URLSearchParams({
                    token: token, usn: currentUsn, face_image: lastDirectFaceImage
                })
            });
            var data = {};
            try { data = await response.json(); } catch (e) { data = {}; }
            if (response.ok && data.attendance_marked) {
                setStatus('✅ Attendance marked PRESENT at ' + (data.marked_at || ''), 'success');
            } else if (data.already_recorded) {
                setStatus('Already recorded — no duplicate was created.', 'warning');
            } else {
                setStatus(data.error || 'Final verification failed. Please retry.', 'danger');
                startBtn.disabled = false;
            }
        } catch (err) {
            setStatus('Network error while confirming attendance. Please retry.', 'danger');
            startBtn.disabled = false;
        }
    }

    window.addEventListener('pagehide', function () {
        if (stream) { stream.getTracks().forEach(function (t) { t.stop(); }); }
    });
})();
