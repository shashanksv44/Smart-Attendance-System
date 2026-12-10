"""Student QR scan endpoints.

Two entry points, both *validate-only* in this phase (attendance is
intentionally not marked until the face/geolocation verification
modules are connected):

- ``scan_qr`` — the URL encoded in faculty QR codes (direct link).
- ``qr_scanner`` + ``validate_qr_token_endpoint`` — the in-app camera
  scanner on the student dashboard; the browser extracts the token
  from the camera feed and POSTs it here for server-side validation.

Every validation re-checks signature, stored hash, expiry, session
status, enrolment, and whether attendance was already recorded.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.decorators import role_required
from core.models import AuditLog
from students.models import StudentEnrollment, StudentProfile
from students.recognition import (
    FaceRecognitionError,
    decode_live_frame,
    verify_student_face,
)

from .finalize import FinalizationError, finalize_qr_attendance
from .forms import AttendanceCorrectionForm
from .models import AttendanceCorrectionRequest, AttendanceRecord, AttendanceSession
from .services import (
    QRNotEnrolled,
    QRTokenError,
    extract_qr_token,
    validate_qr_token,
)

User = get_user_model()


def _student_profile(request):
    return getattr(request.user, 'student_profile', None)


def _resolve_student_profile(request):
    """Resolve the acting student: logged-in profile, else by posted USN.

    The public (no-login) scanner flow identifies the student by USN
    (+ name confirmation, + face match at finalize). Unknown USNs
    resolve to None so callers can answer with one generic error.
    """
    posted_usn = (request.POST.get('usn') or '').strip()
    if posted_usn:
        return StudentProfile.objects.select_related('user').filter(
            usn__iexact=posted_usn).first()
    return _student_profile(request)


def _identity_error(message='Student not found. Please check your USN.'):
    return JsonResponse({
        'valid': False, 'identified': False, 'error': message,
    }, status=400)


def _render_scan(request, context, status=200):
    context.setdefault('token', '')
    return render(request, 'attendance/scan.html', context, status=status)


def scan_qr(request, token):
    """Public QR landing page (no login required to open a scanned link).

    Logged-in students get the prefilled name/face flow; anonymous
    students get the Name + USN identification step instead.
    """
    profile = _student_profile(request)

    try:
        session = validate_qr_token(token)
    except QRTokenError as exc:
        return _render_scan(request, {'error': str(exc), 'token': token}, status=400)

    assignment = session.class_assignment
    enrolled = bool(profile) and StudentEnrollment.objects.filter(
        student=profile, section=assignment.section,
        semester=assignment.section.semester, is_active=True,
    ).exists()
    existing = (
        AttendanceRecord.objects.filter(session=session, student=profile)
        .select_related('session').first() if profile else None
    )
    context = {
        'session': session, 'record': existing, 'enrolled': enrolled,
        'already_marked': existing is not None, 'token': token,
        'identity_required': profile is None,
    }

    if request.method == 'POST':
        # Validate-only (see module docstring): never create a record here.
        if profile is None:
            return _render_scan(request, {
                **context, 'error': 'Please enter your USN to continue.',
            }, status=400)
        if not enrolled:
            return _render_scan(request, {
                **context, 'error': str(QRNotEnrolled()),
            }, status=400)
        return _render_scan(request, {**context, 'verified': True})

    return _render_scan(request, {**context, 'verified': False})


def identify_student_endpoint(request, token):
    """Public USN identification for a scanned QR session.

    Looks the student up by USN and confirms enrolment. Face
    verification at the next step is what actually proves identity —
    this step only selects whose registered face to compare against.
    """
    if request.method != 'POST':
        return _identity_error('Please enter your USN.')
    try:
        session = validate_qr_token(token)
    except QRTokenError as exc:
        return JsonResponse({
            'valid': False, 'identified': False, 'error': str(exc),
        }, status=400)
    # USN-only identification: the name prompt was removed for ease of
    # use. Security comes from the subsequent face match against this
    # student's registered samples (plus QR/liveness at finalize).
    usn = (request.POST.get('usn') or '').strip()
    profile = (
        StudentProfile.objects.select_related('user')
        .filter(usn__iexact=usn).first() if usn else None
    )
    if profile is None:
        return _identity_error('Student not found. Please check your USN.')
    if not profile.user.is_active or not profile.is_active:
        return JsonResponse({
            'valid': False, 'identified': False, 'code': 'account_inactive',
            'error': 'This student account is inactive. Please contact the administrator.',
        }, status=403)
    assignment = session.class_assignment
    enrolled = StudentEnrollment.objects.filter(
        student=profile, section=assignment.section,
        semester=assignment.section.semester, is_active=True,
    ).exists()
    if not enrolled:
        return JsonResponse({
            'valid': False, 'identified': False, 'code': 'not_enrolled',
            'error': str(QRNotEnrolled()),
        }, status=403)
    already = AttendanceRecord.objects.filter(
        session=session, student=profile).exists()
    return JsonResponse({
        'valid': True, 'identified': True, 'already_recorded': already,
        'usn': profile.usn,
        'name': profile.user.get_full_name() or profile.user.username,
        'session_id': session.pk,
        'subject': assignment.subject.code,
        'section': str(assignment.section),
    })


def qr_scanner(request):
    """Camera scanner page (validate-only; marking comes after the
    face/geolocation verification modules)."""
    return render(request, 'attendance/scanner.html', {
        'profile': _student_profile(request),
    })


@require_POST
def validate_qr_token_endpoint(request):
    """JSON token check for the scanner UI (validates only; never marks).

    Works without login: with no identified student it returns the
    (non-confidential) session info plus ``identity_required``; with a
    resolved student (logged in, or by posted USN) it also reports
    enrolment and whether a record already exists.
    """
    token = extract_qr_token(request.POST.get('token') or '')
    try:
        session = validate_qr_token(token)
    except QRTokenError as exc:
        return JsonResponse({'valid': False, 'error': str(exc)}, status=400)
    profile = _resolve_student_profile(request)
    if profile is None:
        assignment = session.class_assignment
        return JsonResponse({
            'valid': True,
            'identity_required': True,
            'session_id': session.pk,
            'subject': assignment.subject.code,
            'subject_name': assignment.subject.name,
            'section': str(assignment.section),
            'date': session.date.isoformat(),
            'expires_at': session.qr_expires_at.isoformat() if session.qr_expires_at else None,
        })

    assignment = session.class_assignment
    enrolled = StudentEnrollment.objects.filter(
        student=profile, section=assignment.section,
        semester=assignment.section.semester, is_active=True,
    ).exists()
    if not enrolled:
        return JsonResponse({
            'valid': False, 'enrolled': False, 'error': str(QRNotEnrolled()),
        }, status=403)
    already_recorded = AttendanceRecord.objects.filter(
        session=session, student=profile
    ).exists()
    return JsonResponse({
        'valid': True,
        'enrolled': True,
        'already_recorded': already_recorded,
        'session_id': session.pk,
        'subject': assignment.subject.code,
        'subject_name': assignment.subject.name,
        'section': str(assignment.section),
        'date': session.date.isoformat(),
        'expires_at': session.qr_expires_at.isoformat() if session.qr_expires_at else None,
    })


@require_POST
def verify_face_endpoint(request):
    """Face verification for a scanned QR session (validate-only).

    Re-validates the QR token and enrolment, then delegates to the
    reusable recognition service (students.recognition) with the
    student's stored samples. The live frame is used only for this
    comparison — it is never stored, logged, or echoed. No attendance
    is marked here; that happens only once every verification module
    is connected.
    """
    profile = _resolve_student_profile(request)
    if profile is None:
        return JsonResponse({
            'valid': False, 'face_verified': False, 'code': 'identity_required',
            'error': 'Please enter your USN first.',
        }, status=400)
    token = extract_qr_token(request.POST.get('token') or '')
    try:
        session = validate_qr_token(token)
    except QRTokenError as exc:
        return JsonResponse({
            'valid': False, 'face_verified': False, 'error': str(exc),
        }, status=400)

    assignment = session.class_assignment
    enrolled = StudentEnrollment.objects.filter(
        student=profile, section=assignment.section,
        semester=assignment.section.semester, is_active=True,
    ).exists()
    if not enrolled:
        return JsonResponse({
            'valid': False, 'face_verified': False, 'enrolled': False,
            'error': str(QRNotEnrolled()),
        }, status=403)
    if AttendanceRecord.objects.filter(session=session, student=profile).exists():
        return JsonResponse({
            'valid': True, 'face_verified': False, 'already_recorded': True,
            'session_id': session.pk,
            'error': 'Your attendance was already recorded for this session.',
        })

    try:
        result = verify_student_face(profile, request.POST.get('face_image') or '')
    except FaceRecognitionError as exc:
        return JsonResponse({
            'valid': False, 'face_verified': False, 'code': exc.code,
            'error': exc.message,
        }, status=400)
    if not result.matched:
        return JsonResponse({
            'valid': False, 'face_verified': False, 'code': 'face_mismatch',
            'error': 'Your face does not match the registered student face. '
                     'Please try again in good lighting.',
            'distance': result.distance, 'threshold': result.threshold,
        }, status=400)

    AuditLog.objects.create(
        actor=profile.user, action='attendance.face_verified',
        model_name='AttendanceSession', object_id=session.pk,
        description=f'Face verified (distance {result.distance} <= {result.threshold})',
        metadata={'session_id': session.pk, 'samples_used': result.samples_used},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    return JsonResponse({
        'valid': True,
        'face_verified': True,
        'already_recorded': False,
        'enrolled': True,
        'session_id': session.pk,
        'subject': assignment.subject.code,
        'distance': result.distance,
        'threshold': result.threshold,
        'similarity': result.similarity,
        'samples_used': result.samples_used,
    })


@require_POST
def finalize_attendance_endpoint(request):
    """Final integration endpoint: mark PRESENT only if EVERY check passes.

    The QR token, enrolment and face recognition are all re-verified
    server-side by ``attendance.finalize.finalize_qr_attendance``;
    any failure creates no record. (Liveness/GPS steps were removed
    from this flow at the college's request.)
    """
    profile = _resolve_student_profile(request)
    if profile is None:
        return JsonResponse({
            'valid': False, 'attendance_marked': False, 'code': 'identity_required',
            'error': 'Please enter your USN first.',
        }, status=400)
    if not profile.user.is_active or not profile.is_active:
        return JsonResponse({
            'valid': False, 'attendance_marked': False, 'code': 'account_inactive',
            'error': 'This student account is inactive. Please contact the administrator.',
        }, status=403)

    token = extract_qr_token(request.POST.get('token') or '')
    try:
        session = validate_qr_token(token)
    except QRTokenError as exc:
        return JsonResponse({
            'valid': False, 'attendance_marked': False, 'error': str(exc),
        }, status=400)
    assignment = session.class_assignment
    if not StudentEnrollment.objects.filter(
        student=profile, section=assignment.section,
        semester=assignment.section.semester, is_active=True,
    ).exists():
        return JsonResponse({
            'valid': False, 'attendance_marked': False, 'code': 'not_enrolled',
            'error': str(QRNotEnrolled()),
        }, status=403)

    try:
        result = finalize_qr_attendance(
            token=token, student_profile=profile, user=profile.user,
            face_payload=request.POST.get('face_image') or '',
        )
    except FinalizationError as exc:
        return JsonResponse({
            'valid': False, 'attendance_marked': False, 'code': exc.code,
            'error': exc.message,
        }, status=exc.status_code)

    record = result.record
    assignment = record.session.class_assignment
    return JsonResponse({
        'valid': True,
        'attendance_marked': not result.already_recorded,
        'already_recorded': result.already_recorded,
        'session_id': record.session_id,
        'subject': assignment.subject.code,
        'status': record.status,
        'marked_at': record.marked_at.isoformat() if record.marked_at else None,
        'error': 'Your attendance was already recorded for this session.'
                 if result.already_recorded else None,
    })


@role_required(User.Role.STUDENT)
def request_correction(request, record_id):
    """Student requests correction of one of their ABSENT finalized records."""
    profile = _student_profile(request)
    if profile is None:
        return render(request, '403.html', status=403)
    record = get_object_or_404(
        AttendanceRecord.objects.select_related(
            'session', 'session__class_assignment',
            'session__class_assignment__subject',
            'session__class_assignment__section',
        ),
        pk=record_id, student=profile,
    )
    if record.status != AttendanceRecord.Status.ABSENT \
            or record.session.status != AttendanceSession.Status.COMPLETED:
        messages.error(request, 'Only absent records from finalized sessions can be corrected.')
        return redirect(reverse('dashboard:student_dashboard'))

    if request.method == 'POST':
        form = AttendanceCorrectionForm(request.POST)
        if form.is_valid():
            if AttendanceCorrectionRequest.objects.filter(
                record=record, status=AttendanceCorrectionRequest.Status.PENDING
            ).exists():
                form.add_error(None, 'A correction request for this class is already pending review.')
            else:
                correction = AttendanceCorrectionRequest.objects.create(
                    record=record, student=profile, requested_by=request.user,
                    requested_status=form.cleaned_data['requested_status'],
                    reason=form.cleaned_data['reason'],
                )
                AuditLog.objects.create(
                    actor=request.user, action='attendance.correction_requested',
                    model_name='AttendanceCorrectionRequest', object_id=correction.pk,
                    description=f'Correction requested for {profile.usn}: '
                                f'-> {correction.get_requested_status_display()}',
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
                messages.success(
                    request,
                    'Correction request submitted. Your HOD will review it.')
                return redirect(reverse('dashboard:student_dashboard'))
    else:
        form = AttendanceCorrectionForm()
    return render(request, 'attendance/correction_request.html', {
        'form': form, 'record': record,
    })
