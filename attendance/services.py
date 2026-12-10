"""Dynamic QR attendance tokens.

Token format (URL-safe, no confidential data — only session id, expiry
and a random nonce, HMAC-signed):

    SA1.<session_id>.<expiry_unix>.<nonce>.<hmac_sha256_hex>

The DB stores the nonce, expiry, and SHA-256(token). Forging or altering
any part fails the HMAC check; a leaked DB therefore reveals no usable
token, and tokens stop working at expiry or when the session closes.
"""

import base64
import hashlib
import hmac
import io
import secrets

import qrcode
from django.conf import settings
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from .models import AttendanceRecord, AttendanceSession

TOKEN_PREFIX = 'SA1'
_SIGNING_KEY = (settings.SECRET_KEY + '|smartattend.qr.v1').encode()


class QRTokenError(Exception):
    """Base for QR validation failures shown to students."""

    default_message = 'This QR code is invalid.'

    def __init__(self, message=None):
        super().__init__(message or self.default_message)


class QRTokenInvalid(QRTokenError):
    default_message = 'This QR code is invalid or has been tampered with.'


class QRTokenExpired(QRTokenError):
    default_message = 'This QR code has expired. Ask your faculty to start a new session.'


class QRSessionClosed(QRTokenError):
    default_message = 'This attendance session is closed.'


class QRDuplicateAttendance(QRTokenError):
    default_message = 'Your attendance has already been recorded for this session.'


class QRNotEnrolled(QRTokenError):
    default_message = 'You are not enrolled in this class.'


def token_hash(raw_token):
    return hashlib.sha256(raw_token.encode()).hexdigest()


def generate_qr_token(session):
    """Rebuild the signed token for a QR session (deterministic)."""
    if not session.qr_nonce or not session.qr_expires_at:
        raise ValueError('Session has no QR nonce/expiry; cannot build a QR token.')
    payload = f'{session.pk}.{int(session.qr_expires_at.timestamp())}.{session.qr_nonce}'
    signature = hmac.new(_SIGNING_KEY, payload.encode(), hashlib.sha256).hexdigest()
    return f'{TOKEN_PREFIX}.{payload}.{signature}'


def new_qr_nonce():
    """256 bits of URL-safe randomness (``secrets`` CSPRNG)."""
    return secrets.token_urlsafe(32)


def extract_qr_token(text):
    """Extract the token from scanned QR text.

    Accepts a raw token, a relative scan path, or a full scan URL (the
    form faculty QR codes encode). Anything else is returned stripped —
    backend validation will reject it.
    """
    value = (text or '').strip()
    marker = '/attendance/scan/'
    if marker in value:
        tail = value.split(marker, 1)[1]
        return tail.split('/')[0].split('?')[0].split('#')[0].strip()
    return value.split()[0] if value else ''


def qr_payload_url(request, session):
    """Absolute scan URL encoded in the QR image (anonymous-safe path)."""
    token = generate_qr_token(session)
    path = reverse('attendance:scan', kwargs={'token': token})
    return request.build_absolute_uri(path)


def make_qr_image_data_uri(payload):
    """Render a QR PNG and return it as a base64 data URI for <img src>."""
    qr = qrcode.QRCode(
        version=None, error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8, border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    buffer = io.BytesIO()
    qr.make_image(fill_color='black', back_color='white').save(buffer, format='PNG')
    encoded = base64.b64encode(buffer.getvalue()).decode()
    return f'data:image/png;base64,{encoded}'


def validate_qr_token(raw_token, now=None):
    """Validate a scanned token and return its session.

    Raises QRTokenInvalid / QRTokenExpired / QRSessionClosed. Validation
    is purely server-side: signature, stored-token hash, expiry, and
    session status are all re-checked on every call.
    """
    now = now or timezone.now()
    parts = (raw_token or '').split('.')
    if len(parts) != 5 or parts[0] != TOKEN_PREFIX:
        raise QRTokenInvalid()
    _prefix, sid, exp, nonce, signature = parts
    payload = f'{sid}.{exp}.{nonce}'
    expected_sig = hmac.new(_SIGNING_KEY, payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected_sig):
        raise QRTokenInvalid()
    try:
        session = (
            AttendanceSession.objects.select_related('class_assignment')
            .get(pk=int(sid))
        )
    except (AttendanceSession.DoesNotExist, ValueError, TypeError):
        raise QRTokenInvalid()

    if (
        session.method != 'QR'
        or not session.qr_nonce
        or not session.qr_token_hash
        or not session.qr_expires_at
        or not hmac.compare_digest(nonce, session.qr_nonce)
        or int(exp) != int(session.qr_expires_at.timestamp())
        or not hmac.compare_digest(token_hash(raw_token), session.qr_token_hash)
    ):
        raise QRTokenInvalid()
    if session.qr_expires_at <= now:
        raise QRTokenExpired()
    if session.status == AttendanceSession.Status.COMPLETED or \
            session.status == AttendanceSession.Status.CANCELLED:
        raise QRSessionClosed()
    if session.status != AttendanceSession.Status.ONGOING:
        raise QRSessionClosed('This attendance session is not accepting attendance.')
    return session


def mark_attendance_by_qr(raw_token, student_profile, user):
    """Validate the token and record PRESENT (once) for this student."""
    session = validate_qr_token(raw_token)
    assignment = session.class_assignment
    enrolled = assignment.section.student_enrollments.filter(
        student=student_profile,
        semester=assignment.section.semester,
        is_active=True,
    ).exists()
    if not enrolled:
        raise QRNotEnrolled()
    if AttendanceRecord.objects.filter(session=session, student=student_profile).exists():
        raise QRDuplicateAttendance()
    try:
        with transaction.atomic():
            return AttendanceRecord.objects.create(
                session=session, student=student_profile,
                status=AttendanceRecord.Status.PRESENT,
                method='QR', marked_by=user,
            )
    except IntegrityError:
        raise QRDuplicateAttendance()
