"""Server-side validation of live-webcam face samples.

Frames arrive from the browser as JPEG data URLs drawn from the live
``getUserMedia`` video (there is deliberately no file-upload field).
Every frame is re-validated here — never trust the client:

* must be valid base64 JPEG of sane size/dimensions (Pillow),
* must be byte-distinct from the other samples (anti-replay of one frame),
* must contain a detectable face (OpenCV Haar cascade).
"""

import base64
import binascii
import hashlib
import io
import json

import cv2
import numpy as np
from django.core.exceptions import ValidationError
from PIL import Image

REQUIRED_FACE_SAMPLES = 5
MAX_FACE_IMAGE_BYTES = 1 * 1024 * 1024  # 1 MB per frame (canvas JPEGs are far smaller)
MIN_FACE_IMAGE_BYTES = 1024
MIN_WIDTH, MIN_HEIGHT = 160, 120
DATA_URL_PREFIX = 'data:image/jpeg;base64,'

_cascade = None


def _get_cascade():
    global _cascade
    if _cascade is None:
        _cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
        )
        if _cascade.empty():
            raise ValidationError('Face detection is unavailable on the server.')
    return _cascade


def detect_faces(gray_image):
    """Face bounding boxes ``[(x, y, w, h), ...]`` in a grayscale frame."""
    faces = _get_cascade().detectMultiScale(
        gray_image, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40)
    )
    return [(int(x), int(y), int(w), int(h)) for (x, y, w, h) in faces]


def detect_face_count(gray_image):
    """Number of faces OpenCV finds in a grayscale frame."""
    return len(detect_faces(gray_image))


def inspect_face_samples(raw_value):
    """Validate the posted JSON list of data URLs.

    Returns a list of dicts: {data, hash, width, height} (bytes are the
    raw JPEG bytes). Raises ValidationError with a user-facing message.
    """
    try:
        items = json.loads(raw_value or '[]')
    except (json.JSONDecodeError, TypeError):
        raise ValidationError('Face capture data is invalid. Please recapture your samples.')
    if not isinstance(items, list):
        raise ValidationError('Face capture data is invalid. Please recapture your samples.')
    if len(items) != REQUIRED_FACE_SAMPLES:
        raise ValidationError(
            f'Please capture exactly {REQUIRED_FACE_SAMPLES} face samples '
            f'(got {len(items)}).'
        )

    samples, seen_hashes = [], set()
    for item in items:
        if not isinstance(item, str) or not item.startswith(DATA_URL_PREFIX):
            raise ValidationError('Face samples must come from the live webcam capture.')
        try:
            data = base64.b64decode(item[len(DATA_URL_PREFIX):], validate=True)
        except (binascii.Error, ValueError):
            raise ValidationError('A face sample could not be decoded. Please recapture it.')
        if not (MIN_FACE_IMAGE_BYTES <= len(data) <= MAX_FACE_IMAGE_BYTES):
            raise ValidationError('A face sample has an invalid size. Please recapture it.')

        image_hash = hashlib.sha256(data).hexdigest()
        if image_hash in seen_hashes:
            raise ValidationError('Duplicate face samples are not allowed. Please recapture.')
        seen_hashes.add(image_hash)

        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format != 'JPEG':
                    raise ValidationError('Face samples must be JPEG images from the webcam.')
                width, height = image.size
        except ValidationError:
            raise
        except Exception:
            raise ValidationError('A face sample is not a valid image. Please recapture it.')
        if width < MIN_WIDTH or height < MIN_HEIGHT:
            raise ValidationError('Face sample resolution is too low. Please recapture.')

        frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if frame is None:
            raise ValidationError('A face sample could not be read. Please recapture it.')
        if detect_face_count(frame) < 1:
            raise ValidationError(
                'A face could not be detected in one of the samples. '
                'Please recapture in good lighting, facing the camera.'
            )

        samples.append({'data': data, 'hash': image_hash, 'width': width, 'height': height})
    return samples
