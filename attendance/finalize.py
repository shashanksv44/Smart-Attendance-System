"""Atomic finalization of QR attendance.

``finalize_qr_attendance`` is the ONLY path that creates a PRESENT
record from the scanner flow. It re-verifies every condition
server-side, in order, and only then writes:

  1. student logged in (caller/auth) and account+profile active
  2. QR signature/hash valid and unexpired
  3. session currently active (ONGOING)
  4. student actively enrolled in the session's class
  5. no existing record for this student+session
  6. live face matches the registered face (LBPH)

Any failure raises FinalizationError and creates nothing. On success
the record is created in a transaction (unique constraint is the
final duplicate guard) with the server-side ``marked_at`` timestamp,
linked to the student and — via the session — subject and faculty.
Biometric frames are never persisted here.
"""

from dataclasses import dataclass

from django.db import IntegrityError, transaction

from core.models import AuditLog
from students.models import StudentEnrollment
from students.recognition import FaceRecognitionError, verify_student_face

from .models import AttendanceMethod, AttendanceRecord
from .services import (
    QRSessionClosed,
    QRTokenError,
    QRTokenExpired,
    validate_qr_token,
)


class FinalizationError(Exception):
    def __init__(self, message, code, status_code=400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class FinalizeResult:
    record: object
    already_recorded: bool
    face_distance: float | None = None


def finalize_qr_attendance(*, token, student_profile, user, face_payload):
    # 1. Account active ---------------------------------------------------
    if not getattr(user, 'is_active', False) or not student_profile.is_active:
        raise FinalizationError(
            'This student account is inactive. Please contact the administrator.',
            'account_inactive', status_code=403)

    # 2-4. QR valid, unexpired, session active ------------------------------
    try:
        session = validate_qr_token(token)
    except QRTokenExpired as exc:
        raise FinalizationError(str(exc), 'expired_token')
    except QRSessionClosed as exc:
        raise FinalizationError(str(exc), 'session_closed')
    except QRTokenError as exc:
        raise FinalizationError(str(exc), 'invalid_token')

    # 5. Enrolled ------------------------------------------------------------
    assignment = session.class_assignment
    enrolled = StudentEnrollment.objects.filter(
        student=student_profile, section=assignment.section,
        semester=assignment.section.semester, is_active=True,
    ).exists()
    if not enrolled:
        raise FinalizationError(
            'You are not enrolled in this class.', 'not_enrolled', status_code=403)

    # 9 (checked early, before expensive biometrics). Not already marked.
    existing = AttendanceRecord.objects.filter(
        session=session, student=student_profile).first()
    if existing is not None:
        return FinalizeResult(record=existing, already_recorded=True)

    # 6. Face recognition -----------------------------------------------------
    try:
        face = verify_student_face(student_profile, face_payload)
    except FaceRecognitionError as exc:
        raise FinalizationError(exc.message, exc.code)
    if not face.matched:
        raise FinalizationError(
            'Your face does not match the registered student face. '
            'Please try again in good lighting.',
            'face_mismatch')

    # All checks passed: create the PRESENT record atomically. --------------
    with transaction.atomic():
        # Re-check inside the transaction; the DB unique constraint on
        # (session, student) is the final guard against races.
        existing = AttendanceRecord.objects.filter(
            session=session, student=student_profile).first()
        if existing is not None:
            return FinalizeResult(record=existing, already_recorded=True)
        try:
            record = AttendanceRecord.objects.create(
                session=session,
                student=student_profile,
                status=AttendanceRecord.Status.PRESENT,
                method=AttendanceMethod.QR,
                marked_by=user,
            )
        except IntegrityError:
            existing = AttendanceRecord.objects.get(
                session=session, student=student_profile)
            return FinalizeResult(record=existing, already_recorded=True)
        AuditLog.objects.create(
            actor=user, action='attendance.marked_present',
            model_name='AttendanceRecord', object_id=record.pk,
            description=f'QR attendance marked present for {student_profile.usn}',
            metadata={'session_id': session.pk, 'method': 'QR'},
            ip_address=None,
        )
    return FinalizeResult(
        record=record, already_recorded=False, face_distance=face.distance)
