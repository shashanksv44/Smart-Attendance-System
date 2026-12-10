// SmartAttend student registration: cascading sections + live face capture.
// Frames come only from the getUserMedia video below — there is no upload
// input anywhere on the page, and the server re-validates every frame.
'use strict';

(function () {
    var REQUIRED = 5;
    var PROMPTS = [
        'Look straight at the camera',
        'Turn your head slightly to your left',
        'Turn your head slightly to your right',
        'Move a little closer to the camera',
        'Back to a neutral position, look straight'
    ];

    var video = document.getElementById('cameraVideo');
    var canvas = document.getElementById('captureCanvas');
    var consent = document.getElementById('id_consent');
    var hiddenInput = document.getElementById('id_face_samples');
    var startBtn = document.getElementById('startCameraBtn');
    var captureBtn = document.getElementById('captureBtn');
    var clearBtn = document.getElementById('clearSamplesBtn');
    var submitBtn = document.getElementById('registerSubmitBtn');
    var statusEl = document.getElementById('faceStatus');
    var promptEl = document.getElementById('capturePrompt');
    var countEl = document.getElementById('sampleCount');
    var thumbsEl = document.getElementById('sampleThumbs');
    var cameraAlert = document.getElementById('cameraAlert');

    var samples = [];
    try {
        var existing = JSON.parse(hiddenInput.value || '[]');
        if (Array.isArray(existing)) { samples = existing.filter(function (s) { return typeof s === 'string'; }); }
    } catch (e) { samples = []; }

    var streaming = false;
    var faceDetected = false;
    var faceDetectorMP = null;
    var mpCamera = null;
    var nativeDetector = null;
    var nativePolling = false;

    function setStatus(text, level) {
        statusEl.textContent = text;
        statusEl.className = 'badge rounded-pill text-bg-' + level;
    }

    function showCameraAlert(message, level) {
        if (!cameraAlert) { return; }
        cameraAlert.textContent = message;
        cameraAlert.className = 'alert alert-' + (level || 'danger');
        cameraAlert.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }

    function hideCameraAlert() {
        if (cameraAlert) { cameraAlert.classList.add('d-none'); }
    }

    var BLOCKED_MESSAGE = 'Camera is BLOCKED for this site in your browser, so it cannot start. Click the camera/lock icon on the LEFT of the address bar → set Camera to Allow for this site → then reload this page and click Start Camera again.';

    async function checkCameraPermission() {
        try {
            if (!navigator.permissions || !navigator.permissions.query) { return; }
            var status = await navigator.permissions.query({ name: 'camera' });
            if (status.state === 'denied') {
                showCameraAlert(BLOCKED_MESSAGE, 'danger');
            }
            status.onchange = function () {
                if (status.state === 'denied') {
                    showCameraAlert(BLOCKED_MESSAGE, 'danger');
                } else {
                    hideCameraAlert();
                }
            };
        } catch (e) { /* Permissions API unsupported: start flow still reports errors */ }
    }

    function renderThumbs() {
        thumbsEl.innerHTML = '';
        for (var i = 0; i < REQUIRED; i++) {
            var slot = document.createElement('div');
            slot.className = 'face-sample-thumb' + (samples[i] ? ' filled' : '');
            if (samples[i]) {
                var img = document.createElement('img');
                img.src = samples[i];
                img.alt = 'Face sample ' + (i + 1);
                slot.appendChild(img);
            } else {
                slot.textContent = 'Sample ' + (i + 1);
            }
            thumbsEl.appendChild(slot);
        }
        countEl.textContent = samples.length + ' / ' + REQUIRED + ' samples captured';
        promptEl.textContent = samples.length < REQUIRED ? PROMPTS[samples.length] : 'All samples captured — you can submit.';
    }

    var lastSyncKey = null;

    function syncAndRender() {
        // MediaPipe callbacks fire ~30x/sec; only touch the DOM (and
        // re-serialize all sample dataURLs) when something changed.
        var key = samples.length + '|' + faceDetected + '|' + streaming + '|' + consent.checked;
        if (key === lastSyncKey) { return; }
        lastSyncKey = key;
        hiddenInput.value = JSON.stringify(samples);
        renderThumbs();
        var ready = samples.length >= REQUIRED && consent.checked;
        submitBtn.disabled = !ready;
        captureBtn.disabled = !(streaming && faceDetected && consent.checked && samples.length < REQUIRED);
        clearBtn.disabled = samples.length === 0;
        // Keep Start enabled so clicking it without consent gives clear
        // feedback (scroll to the checkbox) instead of doing nothing.
        startBtn.disabled = streaming;
    }

    function setFaceDetected(detected) {
        var changed = faceDetected !== detected;
        faceDetected = detected;
        if (!streaming || !changed) { return; }
        if (detected) {
            setStatus('Face detected', 'success');
        } else {
            setStatus('No face detected — face the camera', 'warning');
        }
        syncAndRender();
    }

    function startNativePolling() {
        if (nativePolling || !nativeDetector) { return; }
        nativePolling = true;
        (function poll() {
            if (!nativePolling) { return; }
            nativeDetector.detect(video)
                .then(function (faces) { setFaceDetected(faces.length > 0); })
                .catch(function () { /* frame not ready yet */ })
                .finally(function () { requestAnimationFrame(poll); });
        })();
    }

    function cameraErrorMessage(err) {
        if (err && err.__cameraTimeout) {
            return 'The camera did not respond within 12 seconds. Look for a permission prompt at the top of your browser (or the camera icon in the address bar), allow access, then click Start Camera again. If another app is using the webcam, close it first.';
        }
        var name = (err && err.name) || '';
        if (!window.isSecureContext) {
            return 'Camera access needs a secure page: open this site over HTTPS, or via http://localhost on this device.';
        }
        if (name === 'NotAllowedError' || name === 'SecurityError') {
            return 'Camera access was denied. Click the camera/lock icon in your browser address bar, set Camera to Allow for this site, then click Start Camera again.';
        }
        if (name === 'NotFoundError' || name === 'OverconstrainedError') {
            return 'No webcam was found on this device. Connect a camera, or try another device/browser.';
        }
        if (name === 'NotReadableError') {
            return 'Your webcam appears to be in use by another app (video call, OBS, etc.). Close it and try again.';
        }
        if (name === 'NotSupportedError') {
            return 'This browser does not support camera access here. Please try a current Chrome/Edge browser over localhost or HTTPS.';
        }
        return 'Could not start the webcam. Allow camera access and use a secure page (localhost or HTTPS), then try again.';
    }

    function withCameraTimeout(promise, ms) {
        var timedOut = false;
        var timeoutPromise = new Promise(function (_resolve, reject) {
            setTimeout(function () {
                timedOut = true;
                var err = new Error('Camera start timed out');
                err.__cameraTimeout = true;
                reject(err);
            }, ms);
        });
        promise.then(function (stream) {
            if (timedOut) {
                stream.getTracks().forEach(function (t) { t.stop(); });
            }
        }).catch(function () { /* original error surfaces via race */ });
        return Promise.race([promise, timeoutPromise]);
    }

    async function openCameraStream() {
        if (!window.isSecureContext) {
            var err = new Error('Insecure context');
            err.name = 'SecurityError';
            throw err;
        }
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            var err2 = new Error('getUserMedia unavailable');
            err2.name = 'NotSupportedError';
            throw err2;
        }
        try {
            return await withCameraTimeout(navigator.mediaDevices.getUserMedia({
                video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: { ideal: 'user' } },
                audio: false
            }), 12000);
        } catch (err) {
            if (err.name === 'OverconstrainedError') {
                return await withCameraTimeout(
                    navigator.mediaDevices.getUserMedia({ video: true, audio: false }), 12000);
            }
            throw err;
        }
    }

    function detectorUnavailableFallback() {
        // The server's Haar check validates every captured sample, so
        // capture can proceed even if in-browser detection is unavailable.
        setStatus('Camera on — browser face detection unavailable; captures are checked by the server', 'warning');
        setFaceDetected(true);
    }

    function startDetectorInBackground() {
        if (window.FaceDetection) {
            try {
                faceDetectorMP = new FaceDetection({
                    locateFile: function (file) {
                        return 'https://cdn.jsdelivr.net/npm/@mediapipe/face_detection/' + file;
                    }
                });
                faceDetectorMP.setOptions({ model: 'short', minDetectionConfidence: 0.5 });
                faceDetectorMP.onResults(function (results) {
                    setFaceDetected(((results && results.detections) || []).length > 0);
                });
                (async function () {
                    try {
                        while (streaming && faceDetectorMP) {
                            await faceDetectorMP.send({ image: video });
                            // Throttle detection to ~10 fps: presence only
                            // needs coarse updates, and an unthrottled loop
                            // can peg the CPU and freeze the tab.
                            await new Promise(function (r) { setTimeout(r, 100); });
                        }
                    } catch (e) {
                        if (streaming) {
                            if ('FaceDetector' in window) {
                                nativeDetector = new FaceDetector({ fast: true, maxDetectedFaces: 1 });
                                startNativePolling();
                            } else {
                                detectorUnavailableFallback();
                            }
                        }
                    }
                })();
                return;
            } catch (e) {
                /* fall through to native/unavailable handling below */
            }
        }
        if ('FaceDetector' in window) {
            nativeDetector = new FaceDetector({ fast: true, maxDetectedFaces: 1 });
            startNativePolling();
        } else {
            detectorUnavailableFallback();
        }
    }

    async function startCamera() {
        if (streaming) { return; }
        if (!consent.checked) {
            setStatus('Please tick the consent checkbox below first, then click Start Camera again.', 'warning');
            promptEl.textContent = 'Tick the consent box below, then Start Camera.';
            consent.scrollIntoView({ behavior: 'smooth', block: 'center' });
            consent.focus();
            return;
        }
        setStatus('Starting camera — allow access if your browser asks…', 'secondary');
        promptEl.textContent = 'Look straight at the camera';
        try {
            // Fast-fail when permission was previously denied (Chrome will
            // not re-prompt); tell the student exactly how to unblock it.
            if (navigator.permissions && navigator.permissions.query) {
                var perm = await navigator.permissions.query({ name: 'camera' }).catch(function () { return null; });
                if (perm && perm.state === 'denied') {
                    streaming = false;
                    setStatus('Camera unavailable', 'danger');
                    syncAndRender();
                    promptEl.textContent = BLOCKED_MESSAGE;
                    showCameraAlert(BLOCKED_MESSAGE, 'danger');
                    return;
                }
            }
            var stream = await openCameraStream();
            video.srcObject = stream;
            try { await video.play(); } catch (e) { /* preview stream still attached */ }
            streaming = true;
            hideCameraAlert();
            setStatus('Camera on — starting face detection…', 'secondary');
            syncAndRender();
            startDetectorInBackground();
        } catch (err) {
            streaming = false;
            if (video.srcObject) {
                video.srcObject.getTracks().forEach(function (t) { t.stop(); });
                video.srcObject = null;
            }
            setStatus('Camera unavailable', 'danger');
            syncAndRender();
            promptEl.textContent = cameraErrorMessage(err);
            showCameraAlert(cameraErrorMessage(err), 'danger');
        }
    }

    function captureSample() {
        if (!streaming || !faceDetected || samples.length >= REQUIRED) { return; }
        var w = video.videoWidth || 640;
        var h = video.videoHeight || 480;
        canvas.width = w;
        canvas.height = h;
        var ctx = canvas.getContext('2d');
        ctx.translate(w, 0);
        ctx.scale(-1, 1); // match the mirrored preview
        ctx.drawImage(video, 0, 0, w, h);
        var dataUrl = canvas.toDataURL('image/jpeg', 0.85);
        if (samples.indexOf(dataUrl) !== -1) {
            setStatus('Duplicate frame — hold still and recapture', 'warning');
            return;
        }
        samples.push(dataUrl);
        if (samples.length >= REQUIRED) {
            setStatus('All samples captured', 'success');
        }
        syncAndRender();
    }

    function stopCamera() {
        nativePolling = false;
        if (video.srcObject) {
            video.srcObject.getTracks().forEach(function (t) { t.stop(); });
        }
        streaming = false;
    }

    if (startBtn) {
        startBtn.addEventListener('click', function () { startCamera(); });
        captureBtn.addEventListener('click', captureSample);
        clearBtn.addEventListener('click', function () {
            samples = [];
            syncAndRender();
        });
        consent.addEventListener('change', syncAndRender);
        window.addEventListener('pagehide', stopCamera);
        checkCameraPermission();
        video.addEventListener('click', function () {
            if (video.srcObject && video.paused) {
                video.play().catch(function () { /* server check still applies on capture */ });
            }
        });
    }
    syncAndRender();

    // -- branch/semester -> section cascade --------------------------------
    var branchSelect = document.getElementById('id_branch');
    var semesterSelect = document.getElementById('id_semester');
    var sectionSelect = document.getElementById('id_section');
    var sectionsDataEl = document.getElementById('sectionsData');
    if (branchSelect && semesterSelect && sectionSelect && sectionsDataEl) {
        var allSections = [];
        try { allSections = JSON.parse(sectionsDataEl.textContent || '[]'); } catch (e) { allSections = []; }
        var initialSection = sectionSelect.getAttribute('data-selected-value') || '';

        function populateSections() {
            var branchId = branchSelect.value;
            var semesterId = semesterSelect.value;
            var previous = sectionSelect.value || initialSection;
            sectionSelect.innerHTML = '';
            var placeholder = document.createElement('option');
            placeholder.value = '';
            if (!branchId || !semesterId) {
                placeholder.textContent = 'Select branch and semester first';
                sectionSelect.appendChild(placeholder);
                sectionSelect.disabled = true;
                return;
            }
            sectionSelect.disabled = false;
            placeholder.textContent = 'Select section';
            sectionSelect.appendChild(placeholder);
            allSections
                .filter(function (s) { return String(s.branch_id) === branchId && String(s.semester_id) === semesterId; })
                .forEach(function (s) {
                    var opt = document.createElement('option');
                    opt.value = s.id;
                    opt.textContent = s.label;
                    if (String(s.id) === String(previous)) { opt.selected = true; }
                    sectionSelect.appendChild(opt);
                });
        }
        branchSelect.addEventListener('change', populateSections);
        semesterSelect.addEventListener('change', populateSections);
        populateSections();
    }

    // -- show/hide password --------------------------------------------------
    document.querySelectorAll('[data-password-toggle]').forEach(function (btn) {
        btn.addEventListener('click', function () {
            var target = document.getElementById(btn.getAttribute('data-password-toggle'));
            if (!target) { return; }
            var show = target.type === 'password';
            target.type = show ? 'text' : 'password';
            btn.textContent = show ? 'Hide' : 'Show';
            btn.setAttribute('aria-pressed', show ? 'true' : 'false');
        });
    });
})();
