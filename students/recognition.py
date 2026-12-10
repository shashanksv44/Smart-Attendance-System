"""Reusable face recognition service (OpenCV contrib LBPH).

Pipeline: decode image -> detect exactly one face (Haar) -> quality
gate (size / blur / exposure) -> crop+normalise -> LBPH recognizer
trained on the student's registered samples -> distance vs the
configured threshold. There is no dummy/short-circuit path: with no
usable registered samples or no detectable live face this raises
instead of ever returning a match.

Biometric safety: registered images are read from the private DB
BLOBs, never logged, never returned, and live frames exist only for
the duration of one verification call.
"""

import base64
import binascii
import io
from dataclasses import dataclass

import cv2
import numpy as np
from django.conf import settings
from PIL import Image

from .face import MAX_FACE_IMAGE_BYTES, detect_faces

DATA_URL_PREFIXES = ('data:image/jpeg;base64,', 'data:image/png;base64,')


class FaceRecognitionError(Exception):
    """User-facing recognition failure with a stable ``code``."""

    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class FaceVerificationResult:
    matched: bool
    distance: float          # LBPH distance, or 1-similarity for SFace (lower = closer)
    threshold: float
    samples_used: int
    similarity: float | None = None  # SFace median cosine similarity, when used


def _threshold():
    return float(getattr(settings, 'FACE_RECOGNITION_THRESHOLD', 40.0))


def decode_live_frame(payload):
    """Decode a live frame (raw JPEG/PNG bytes or a browser data URL)."""
    if isinstance(payload, str):
        raw = payload.strip()
        for prefix in DATA_URL_PREFIXES:
            if raw.startswith(prefix):
                try:
                    payload = base64.b64decode(raw[len(prefix):], validate=True)
                except (binascii.Error, ValueError):
                    raise FaceRecognitionError(
                        'The captured face image could not be read. Please try again.',
                        'invalid_image',
                    )
                break
        else:
            raise FaceRecognitionError(
                'The captured face image could not be read. Please try again.',
                'invalid_image',
            )
    data = bytes(payload or b'')
    # Floor is only an anti-placeholder sanity bound; real quality
    # (size/blur/exposure) is enforced on the detected face crop below.
    if not (256 <= len(data) <= MAX_FACE_IMAGE_BYTES):
        raise FaceRecognitionError(
            'The captured face image has an invalid size. Please try again.',
            'invalid_image',
        )
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except Exception:
        raise FaceRecognitionError(
            'The captured face image could not be read. Please try again.',
            'invalid_image',
        )
    return data


def _decode_gray(data):
    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if frame is None:
        raise FaceRecognitionError(
            'The face image could not be read. Please try again.', 'invalid_image')
    return frame


def _check_crop_quality(crop):
    """Blur/exposure gate shared by LBPH and SFace extraction."""
    blur = cv2.Laplacian(crop, cv2.CV_64F).var()
    if blur < float(getattr(settings, 'FACE_MIN_LAPLACIAN_VARIANCE', 15.0)):
        raise FaceRecognitionError(
            'The image is too blurry. Hold still in good lighting and try again.',
            'poor_quality',
        )
    mean, std = float(crop.mean()), float(crop.std())
    if mean < 20 or mean > 235 or std < 10:
        raise FaceRecognitionError(
            'The image lighting is too poor. Face a light source and try again.',
            'poor_quality',
        )


def extract_single_face(gray, *, source='live'):
    """Detect exactly one face and return its normalised crop.

    Raises FaceRecognitionError for no/multiple faces or poor quality
    (too small, blurry, or badly exposed). ``source`` only selects the
    wording ('live' vs 'registered').
    """
    faces = detect_faces(gray)
    label = 'live photo' if source == 'live' else 'registered sample'
    if not faces:
        raise FaceRecognitionError(
            f'No face could be detected in the {label}. '
            'Please face the camera in good lighting and try again.',
            'no_face_detected',
        )
    if len(faces) > 1:
        raise FaceRecognitionError(
            f'Multiple faces were detected in the {label}. '
            'Make sure only you are in the frame and try again.',
            'multiple_faces',
        )
    x, y, w, h = faces[0]
    min_size = int(getattr(settings, 'FACE_MIN_FACE_SIZE_PX', 60))
    if w < min_size or h < min_size:
        raise FaceRecognitionError(
            'Your face is too small in the frame. Move closer to the camera and try again.',
            'poor_quality',
        )
    crop = gray[y:y + h, x:x + w]
    if crop.size == 0:
        raise FaceRecognitionError(
            f'No face could be detected in the {label}. Please try again.',
            'no_face_detected',
        )
    _check_crop_quality(crop)
    size = int(getattr(settings, 'FACE_IMAGE_SIZE_PX', 200))
    resized = cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.equalizeHist(resized)


def load_registered_faces(student_profile):
    """Normalised face crops from the student's stored samples.

    Samples that no longer decode/detect are skipped; if none remain,
    raises — verification can never succeed without registered data.
    """
    faces = []
    for sample in student_profile.face_samples.all():
        try:
            faces.append(extract_single_face(
                _decode_gray(bytes(sample.image_data)), source='registered'))
        except FaceRecognitionError:
            continue
    if not faces:
        raise FaceRecognitionError(
            'No usable registered face samples were found for this account. '
            'Please re-register or contact the administrator.',
            'no_registered_samples',
        )
    return faces


_sface_cache = None


def _face_model_paths():
    from pathlib import Path

    base = Path(getattr(settings, 'FACE_MODELS_DIR', 'face_models'))
    return (
        base / getattr(settings, 'FACE_YUNET_MODEL', 'face_detection_yunet_2023mar.onnx'),
        base / getattr(settings, 'FACE_SFACE_MODEL', 'face_recognition_sface_2021dec.onnx'),
    )


def _recognizer_backend():
    configured = str(getattr(settings, 'FACE_RECOGNIZER_BACKEND', 'auto')).lower()
    if configured == 'lbph':
        return 'lbph'
    yunet, sface = _face_model_paths()
    if configured == 'sface':
        return 'sface'
    return 'sface' if yunet.exists() and sface.exists() else 'lbph'


def _load_sface_models():
    global _sface_cache
    if _sface_cache is not None:
        return _sface_cache
    yunet_path, sface_path = _face_model_paths()
    if not yunet_path.exists() or not sface_path.exists():
        raise FaceRecognitionError(
            'Face recognition models are not installed on the server.',
            'recognizer_unavailable')
    detector = cv2.FaceDetectorYN.create(str(yunet_path), '', (320, 320), 0.6, 0.3, 5000)
    recognizer = cv2.FaceRecognizerSF.create(str(sface_path), '')
    _sface_cache = (detector, recognizer)
    return _sface_cache


def _sface_feature(image_bgr):
    """One aligned SFace embedding; raises for no/multiple/poor faces."""
    detector, recognizer = _load_sface_models()
    detector.setInputSize((image_bgr.shape[1], image_bgr.shape[0]))
    _retval, faces = detector.detect(image_bgr)
    if faces is None or len(faces) == 0:
        raise FaceRecognitionError(
            'No face could be detected in the live photo. '
            'Please face the camera in good lighting and try again.',
            'no_face_detected')
    if len(faces) > 1:
        raise FaceRecognitionError(
            'Multiple faces were detected. Make sure only you are in the frame and try again.',
            'multiple_faces')
    face = faces[0]
    x, y, w, h = (int(v) for v in face[:4])
    min_size = int(getattr(settings, 'FACE_MIN_FACE_SIZE_PX', 60))
    if w < min_size or h < min_size:
        raise FaceRecognitionError(
            'Your face is too small in the frame. Move closer to the camera and try again.',
            'poor_quality')
    gray_crop = cv2.cvtColor(image_bgr[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    if gray_crop.size:
        _check_crop_quality(gray_crop)
    aligned = recognizer.alignCrop(image_bgr, face)
    return recognizer.feature(aligned)


def _decode_color(data):
    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise FaceRecognitionError(
            'The face image could not be read. Please try again.', 'invalid_image')
    return frame


def _median_similarity_match(similarities):
    """(matched, median) for cosine similarities vs the configured threshold."""
    sim_threshold = float(getattr(settings, 'FACE_SIMILARITY_THRESHOLD', 0.40))
    median = float(np.median(similarities)) if similarities else 0.0
    return median >= sim_threshold, median, sim_threshold


def _verify_student_face_sface(student_profile, live_payload):
    _detector, recognizer = _load_sface_models()
    live_feature = _sface_feature(_decode_color(decode_live_frame(live_payload)))

    registered_features = []
    for sample in student_profile.face_samples.all():
        try:
            registered_features.append(
                _sface_feature(_decode_color(bytes(sample.image_data))))
        except FaceRecognitionError:
            continue
    if not registered_features:
        raise FaceRecognitionError(
            'No usable registered face samples were found for this account. '
            'Please re-register or contact the administrator.',
            'no_registered_samples')

    similarities = [
        float(recognizer.match(live_feature, feat, cv2.FaceRecognizerSF_FR_COSINE))
        for feat in registered_features
    ]
    matched, median_sim, sim_threshold = _median_similarity_match(similarities)
    return FaceVerificationResult(
        matched=bool(matched),
        distance=round(1.0 - median_sim, 4),
        threshold=round(1.0 - sim_threshold, 4),
        samples_used=len(registered_features),
        similarity=round(median_sim, 4),
    )


def verify_student_face(student_profile, live_payload):
    """Verify a live frame against the student's registered samples.

    Returns a FaceVerificationResult. The SFace backend (when its
    models are present) decides by median cosine similarity vs
    ``settings.FACE_SIMILARITY_THRESHOLD``; the LBPH fallback decides
    by median distance vs ``settings.FACE_RECOGNITION_THRESHOLD``.
    Raises FaceRecognitionError for missing faces, poor quality,
    invalid images, or missing registered samples — never a dummy
    success.
    """
    if _recognizer_backend() == 'sface':
        return _verify_student_face_sface(student_profile, live_payload)
    if not hasattr(cv2, 'face') or \
            not hasattr(cv2.face, 'LBPHFaceRecognizer_create'):
        raise FaceRecognitionError(
            'Face recognition is unavailable on the server '
            '(OpenCV contrib is required).', 'recognizer_unavailable')
    live_gray = _decode_gray(decode_live_frame(live_payload))
    live_face = extract_single_face(live_gray, source='live')
    registered = load_registered_faces(student_profile)

    # Score against EACH registered sample and use the median distance.
    # Nearest-sample matching alone lets an impostor pass by resembling
    # one sample; the genuine student is close to most of their samples.
    distances = []
    for sample_face in registered:
        recognizer = cv2.face.LBPHFaceRecognizer_create(
            radius=1, neighbors=8, grid_x=8, grid_y=8)
        recognizer.train([sample_face], np.array([0]))
        _label, distance = recognizer.predict(live_face)
        distances.append(float(distance))
    median_distance = float(np.median(distances))
    threshold = _threshold()
    return FaceVerificationResult(
        matched=bool(median_distance <= threshold),
        distance=round(median_distance, 2),
        threshold=threshold,
        samples_used=len(registered),
    )
