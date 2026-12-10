import base64
import hashlib
import json
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import unquote

import cv2
import numpy as np

from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from academics.models import (
    Branch,
    ClassAssignment,
    Department,
    Section,
    Semester,
    Subject,
)
from faculty.models import FacultyProfile
from students.models import StudentEnrollment, StudentFaceSample, StudentProfile

from .models import (
    AttendanceCorrectionRequest,
    AttendanceMethod,
    AttendanceRecord,
    AttendanceSession,
)
from .services import (
    QRDuplicateAttendance,
    QRNotEnrolled,
    QRSessionClosed,
    QRTokenExpired,
    QRTokenInvalid,
    generate_qr_token,
    make_qr_image_data_uri,
    mark_attendance_by_qr,
    new_qr_nonce,
    qr_payload_url,
    token_hash,
    validate_qr_token,
)

PASSWORD = 'SmartAttend123!'


@override_settings(FACE_RECOGNIZER_BACKEND='lbph')
class QRAttendanceTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.dept = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.dept, name='Computer Science', code='CSE')
        self.sem3 = Semester.objects.create(semester_number=3, academic_year='2026-27')
        self.section = Section.objects.create(
            branch=self.branch, semester=self.sem3, name='A')
        self.subject = Subject.objects.create(
            code='CS301', name='Database Systems', department=self.dept,
            semester_number=3)

        def make_user(username, role, first=''):
            return self.User.objects.create_user(
                username=username, password=PASSWORD, role=role,
                first_name=first, email=f'{username}@example.com')

        self.faculty_user = make_user('faculty1', self.User.Role.FACULTY, 'Meena')
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user, faculty_id='FAC001', department=self.dept)
        self.assignment = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject, section=self.section)

        self.student_user = make_user('student1', self.User.Role.STUDENT, 'Asha')
        self.student = StudentProfile.objects.create(
            user=self.student_user, usn='1NT24CS001', department=self.dept,
            branch=self.branch)
        StudentEnrollment.objects.create(
            student=self.student, section=self.section, semester=self.sem3)
        self.outsider_user = make_user('student2', self.User.Role.STUDENT, 'Omar')
        self.outsider = StudentProfile.objects.create(
            user=self.outsider_user, usn='1NT24CS099', department=self.dept,
            branch=self.branch)

    # -- helpers ---------------------------------------------------------------
    def make_qr_session(self, status=AttendanceSession.Status.ONGOING,
                        expires_in_minutes=10, start_time='09:00'):
        session = AttendanceSession.objects.create(
            class_assignment=self.assignment, conducted_by=self.faculty,
            date=timezone.localdate(), start_time=start_time,
            method=AttendanceMethod.QR, status=status,
            qr_nonce=new_qr_nonce(),
            qr_expires_at=(timezone.now() + timedelta(minutes=expires_in_minutes))
            .replace(microsecond=0),
        )
        session.qr_token_hash = token_hash(generate_qr_token(session))
        session.save(update_fields=['qr_token_hash'])
        return session

    def scan_url(self, token):
        return reverse('attendance:scan', kwargs={'token': token})

    # -- token generation / validation ------------------------------------------
    def test_token_roundtrip_and_uniqueness(self):
        s1 = self.make_qr_session()
        s2 = self.make_qr_session(start_time='10:00')
        t1, t2 = generate_qr_token(s1), generate_qr_token(s2)
        self.assertNotEqual(t1, t2)
        self.assertNotEqual(s1.qr_nonce, s2.qr_nonce)
        self.assertEqual(validate_qr_token(t1).pk, s1.pk)
        self.assertEqual(validate_qr_token(t2).pk, s2.pk)

    def test_raw_token_is_never_stored(self):
        session = self.make_qr_session()
        token = generate_qr_token(session)
        stored_values = {str(v) for v in session.__dict__.values()}
        self.assertNotIn(token, stored_values)
        self.assertNotEqual(session.qr_token_hash, token)
        self.assertEqual(len(session.qr_token_hash), 64)

    def test_payload_contains_no_confidential_student_info(self):
        session = self.make_qr_session()
        request = RequestFactory().get('/')
        url = qr_payload_url(request, session)
        for secret in ('1NT24CS001', 'Asha', 'student1@example.com', 'FAC001'):
            self.assertNotIn(secret, url)
        self.assertIn('/attendance/scan/', url)

    def test_qr_image_is_a_real_png(self):
        uri = make_qr_image_data_uri('https://example.com/attendance/scan/SA1.x.y.z/')
        self.assertTrue(uri.startswith('data:image/png;base64,'))
        png = base64.b64decode(uri.split(',', 1)[1])
        self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')

    def test_tampered_and_garbage_tokens_rejected(self):
        session = self.make_qr_session()
        token = generate_qr_token(session)
        tampered_sig = token[:-1] + ('0' if token[-1] != '0' else '1')
        parts = token.split('.')
        tampered_expiry = '.'.join([parts[0], parts[1], str(int(parts[2]) + 9999),
                                     parts[3], parts[4]])
        for bad in (tampered_sig, tampered_expiry, 'not-a-token', '', 'SA1.1.2.3.4'):
            with self.subTest(token=bad):
                with self.assertRaises(QRTokenInvalid):
                    validate_qr_token(bad)

    def test_expired_token_rejected(self):
        session = self.make_qr_session(expires_in_minutes=-1)
        with self.assertRaises(QRTokenExpired):
            validate_qr_token(generate_qr_token(session))

    def test_closed_session_token_rejected(self):
        session = self.make_qr_session(status=AttendanceSession.Status.COMPLETED)
        with self.assertRaises(QRSessionClosed):
            validate_qr_token(generate_qr_token(session))

    # -- marking -------------------------------------------------------------------
    def test_mark_attendance_and_duplicate_prevention(self):
        session = self.make_qr_session()
        token = generate_qr_token(session)
        record = mark_attendance_by_qr(token, self.student, self.student_user)
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.method, AttendanceMethod.QR)
        self.assertEqual(record.marked_by, self.student_user)
        with self.assertRaises(QRDuplicateAttendance):
            mark_attendance_by_qr(token, self.student, self.student_user)
        self.assertEqual(AttendanceRecord.objects.filter(session=session).count(), 1)

    def test_mark_attendance_not_enrolled_rejected(self):
        session = self.make_qr_session()
        with self.assertRaises(QRNotEnrolled):
            mark_attendance_by_qr(
                generate_qr_token(session), self.outsider, self.outsider_user)
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    # -- scan endpoint ----------------------------------------------------------------
    def test_scan_link_validates_without_marking(self):
        # This phase is validate-only: neither GET nor POST on the direct
        # scan link creates a record (marking arrives with the face/geo
        # verification modules).
        session = self.make_qr_session()
        token = generate_qr_token(session)
        self.client.force_login(self.student_user)
        response = self.client.get(self.scan_url(token))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'QR code verified')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

        response = self.client.post(self.scan_url(token))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'directUsnInput')  # USN + face interface
        self.assertEqual(AttendanceRecord.objects.count(), 0)

        response = self.client.post(self.scan_url(token))  # repeat scan
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_scan_rejects_invalid_expired_and_closed_tokens(self):
        expired = self.make_qr_session(expires_in_minutes=-5, start_time='08:00')
        closed = self.make_qr_session(
            status=AttendanceSession.Status.COMPLETED, start_time='07:00')
        self.client.force_login(self.student_user)
        for token, message in (
            ('SA1.bogus.token.here.sig', 'invalid'),
            (generate_qr_token(expired), 'expired'),
            (generate_qr_token(closed), 'closed'),
        ):
            with self.subTest(message=message):
                response = self.client.post(self.scan_url(token))
                self.assertEqual(response.status_code, 400)
                self.assertContains(response, message, status_code=400)
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_scan_page_is_public_with_name_usn_identity(self):
        session = self.make_qr_session()
        response = Client().get(self.scan_url(generate_qr_token(session)))
        self.assertEqual(response.status_code, 200)  # no login redirect
        self.assertContains(response, 'directUsnInput')
        # The face-capture script must load in public mode too, or the
        # Confirm USN button/camera stay dead.
        self.assertContains(response, 'scan_direct_face.js')

        self.client.force_login(self.faculty_user)
        response = self.client.get(self.scan_url(generate_qr_token(session)))
        self.assertEqual(response.status_code, 200)  # identity resolved by USN/face

    def test_validate_token_endpoint(self):
        session = self.make_qr_session()
        token = generate_qr_token(session)
        self.client.force_login(self.student_user)
        response = self.client.post(
            reverse('attendance:validate_token'), {'token': token})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['valid'])
        self.assertEqual(response.json()['subject'], 'CS301')
        # Validation alone never marks attendance.
        self.assertEqual(AttendanceRecord.objects.count(), 0)

        response = self.client.post(
            reverse('attendance:validate_token'), {'token': 'SA1.bad.bad.bad.bad'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['valid'])

    # -- faculty workflow --------------------------------------------------------------
    def test_faculty_start_qr_session_via_dashboard_form(self):
        self.client.force_login(self.faculty_user)
        start_dt = timezone.localtime() - timedelta(minutes=5)
        response = self.client.post(reverse('faculty:session_start'), {
            'subject': str(self.subject.pk), 'branch': str(self.branch.pk),
            'semester': str(self.sem3.pk), 'section': str(self.section.pk),
            'date': start_dt.date().isoformat(),
            'start_time': start_dt.strftime('%H:%M'),
            'room': '', 'topic': '', 'method': 'QR', 'qr_expiry_minutes': '15',
        })
        session = AttendanceSession.objects.get(method=AttendanceMethod.QR)
        self.assertRedirects(
            response, reverse('faculty:session_detail', args=[session.pk]),
            fetch_redirect_response=False)
        self.assertTrue(session.qr_nonce)
        self.assertEqual(len(session.qr_token_hash), 64)
        expected_expiry = timezone.make_aware(
            datetime.combine(session.date, session.start_time)
        ) + timedelta(minutes=15)
        self.assertEqual(session.qr_expires_at, expected_expiry)

        detail = self.client.get(reverse('faculty:session_detail', args=[session.pk]))
        self.assertContains(detail, 'data:image/png;base64,')
        self.assertContains(detail, 'data-qr-expires')

    def test_faculty_dashboard_displays_active_qr(self):
        self.make_qr_session()
        self.client.force_login(self.faculty_user)
        response = self.client.get(reverse('dashboard:faculty_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="active-qr"')
        self.assertContains(response, 'data:image/png;base64,')

    def test_closing_session_revokes_qr_display_and_scan(self):
        # A past start_time so the faculty close endpoint accepts the close.
        session = self.make_qr_session(start_time='00:01')
        token = generate_qr_token(session)
        self.client.force_login(self.faculty_user)
        self.client.post(reverse('faculty:session_close', args=[session.pk]))
        detail = self.client.get(reverse('faculty:session_detail', args=[session.pk]))
        self.assertNotContains(detail, 'data:image/png;base64,')

        self.client.force_login(self.student_user)
        response = self.client.post(self.scan_url(token))
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'closed', status_code=400)
        # Closing finalizes the enrolled student as ABSENT (no PRESENT).
        self.assertFalse(AttendanceRecord.objects.filter(
            session=session, status=AttendanceRecord.Status.PRESENT).exists())
        self.assertTrue(AttendanceRecord.objects.filter(
            session=session, student=self.student,
            status=AttendanceRecord.Status.ABSENT).exists())

    # -- student scanner (validate-only) ---------------------------------------
    def test_scanner_page_renders_for_student(self):
        self.client.force_login(self.student_user)
        response = self.client.get(reverse('attendance:scanner'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Start Scan')
        self.assertContains(response, 'html5-qrcode')
        self.assertContains(response, 'student_qr_scanner.js')
        self.assertContains(response, 'Validate QR')
        self.assertNotContains(response, 'Mark Me Present')

    def test_student_dashboard_has_scan_qr_button(self):
        self.client.force_login(self.student_user)
        response = self.client.get(reverse('dashboard:student_dashboard'))
        self.assertContains(response, 'Scan QR')
        self.assertContains(response, reverse('attendance:scanner'))

    def test_scanner_is_public_no_login_required(self):
        # Anonymous and faculty-opened scanner pages render; identity is
        # established by Name+USN+face at finalize, not by login.
        self.assertEqual(Client().get(reverse('attendance:scanner')).status_code, 200)
        self.client.force_login(self.faculty_user)
        self.assertEqual(
            self.client.get(reverse('attendance:scanner')).status_code, 200)

    def test_scanner_js_handles_camera_lock_and_extraction(self):
        from pathlib import Path

        from django.conf import settings

        js = (Path(settings.BASE_DIR) / 'static' / 'js'
              / 'student_qr_scanner.js').read_text(encoding='utf-8')
        self.assertIn('Html5Qrcode', js)
        self.assertIn('BarcodeDetector', js)
        self.assertIn('/attendance/scan/', js)   # token extraction from QR URL
        self.assertIn('locked = true', js)       # first decode wins, no repeats

    def test_validate_endpoint_enrolled_success_creates_no_record(self):
        session = self.make_qr_session()
        token = generate_qr_token(session)
        self.client.force_login(self.student_user)
        for _ in range(2):  # repeated scans still create nothing
            response = self.client.post(
                reverse('attendance:validate_token'), {'token': token})
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertTrue(data['valid'])
            self.assertTrue(data['enrolled'])
            self.assertFalse(data['already_recorded'])
            self.assertEqual(data['subject'], 'CS301')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_validate_endpoint_accepts_full_scan_url(self):
        session = self.make_qr_session()
        full_url = f'http://testserver{self.scan_url(generate_qr_token(session))}'
        self.client.force_login(self.student_user)
        response = self.client.post(
            reverse('attendance:validate_token'), {'token': full_url})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['valid'])

    def test_validate_endpoint_rejects_invalid_expired_closed(self):
        expired = self.make_qr_session(expires_in_minutes=-5, start_time='08:00')
        closed = self.make_qr_session(
            status=AttendanceSession.Status.COMPLETED, start_time='07:00')
        self.client.force_login(self.student_user)
        for token in ('SA1.bad.bad.bad.bad', generate_qr_token(expired),
                      generate_qr_token(closed)):
            with self.subTest(token=token[:12]):
                response = self.client.post(
                    reverse('attendance:validate_token'), {'token': token})
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()['valid'])
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_validate_endpoint_not_enrolled(self):
        session = self.make_qr_session()
        self.client.force_login(self.outsider_user)
        response = self.client.post(
            reverse('attendance:validate_token'),
            {'token': generate_qr_token(session)})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json()['valid'])
        self.assertIn('not enrolled', response.json()['error'])
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_validate_endpoint_reports_already_recorded(self):
        session = self.make_qr_session()
        AttendanceRecord.objects.create(
            session=session, student=self.student,
            status=AttendanceRecord.Status.PRESENT, method='QR')
        self.client.force_login(self.student_user)
        response = self.client.post(
            reverse('attendance:validate_token'),
            {'token': generate_qr_token(session)})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['already_recorded'])
        self.assertEqual(AttendanceRecord.objects.count(), 1)

    def test_validate_endpoint_csrf_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student_user)
        session = self.make_qr_session()
        response = client.post(
            reverse('attendance:validate_token'),
            {'token': generate_qr_token(session)})
        self.assertEqual(response.status_code, 403)

    # -- GPS geofencing ------------------------------------------------------------
    COLLEGE = {'latitude': '12.971600', 'longitude': '77.594600'}
    INSIDE = {'latitude': '12.971870', 'longitude': '77.594600'}   # ~30 m north
    OUTSIDE = {'latitude': '12.973400', 'longitude': '77.594600'}  # ~200 m north


    # -- face verification endpoint --------------------------------------------------
    @staticmethod
    def _pattern(seed, variant=0, size=240):
        rng = np.random.default_rng(seed)
        img = np.full((size, size), 140.0)
        for gy in range(8):
            for gx in range(8):
                angle = np.deg2rad(rng.choice([0, 45, 90, 135]))
                period = rng.uniform(9, 15)
                phase = rng.uniform(0, 6.28)
                y0, x0 = 20 + gy * 25, 20 + gx * 25
                yy, xx = np.mgrid[y0:y0 + 25, x0:x0 + 25]
                wave = np.sin(
                    2 * np.pi * (xx * np.cos(angle) + yy * np.sin(angle)) / period + phase)
                img[y0:y0 + 25, x0:x0 + 25] = 140 + 60 * wave
        if variant:
            noise_rng = np.random.default_rng(seed * 1000 + variant)
            img = img + noise_rng.normal(0, 4, img.shape) + variant * 3
        return np.clip(img, 0, 255).astype(np.uint8)

    @staticmethod
    def _face_data_url(img):
        ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        assert ok
        return 'data:image/jpeg;base64,' + base64.b64encode(bytes(buf.tobytes())).decode()

    def _register_faces(self, seed=7):
        for v in (1, 2, 3):
            ok, buf = cv2.imencode(
                '.jpg', self._pattern(seed, v), [cv2.IMWRITE_JPEG_QUALITY, 90])
            data = bytes(buf.tobytes())
            StudentFaceSample.objects.get_or_create(
                image_hash=hashlib.sha256(data).hexdigest(),
                defaults={
                    'student': self.student, 'image_data': data,
                    'width': 240, 'height': 240, 'consent_given': True,
                })

    def test_face_endpoint_genuine_match_creates_no_record(self):
        self._register_faces()
        session = self.make_qr_session()
        token = generate_qr_token(session)
        self.client.force_login(self.student_user)
        live = self._face_data_url(self._pattern(7, variant=4))
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            for _ in range(2):  # repeated checks still mark nothing
                response = self.client.post(reverse('attendance:verify_face'), {
                    'token': token, 'face_image': live})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()['face_verified'])
                self.assertEqual(response.json()['samples_used'], 3)
                self.assertNotContains(response, 'data:image')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_face_endpoint_mismatch_rejected(self):
        self._register_faces()
        session = self.make_qr_session()
        self.client.force_login(self.student_user)
        live = self._face_data_url(self._pattern(999, variant=1))
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            response = self.client.post(reverse('attendance:verify_face'), {
                'token': generate_qr_token(session), 'face_image': live})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'face_mismatch')
        self.assertFalse(response.json()['face_verified'])
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_face_endpoint_poor_quality_and_invalid_image(self):
        self._register_faces()
        session = self.make_qr_session()
        token = generate_qr_token(session)
        self.client.force_login(self.student_user)
        blank = self._face_data_url(np.full((240, 240), 128, dtype=np.uint8))
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            response = self.client.post(reverse('attendance:verify_face'), {
                'token': token, 'face_image': blank})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'poor_quality')

        response = self.client.post(reverse('attendance:verify_face'), {
            'token': token, 'face_image': 'data:image/jpeg;base64,@@not-base64@@'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'invalid_image')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_face_endpoint_without_registered_samples_never_succeeds(self):
        session = self.make_qr_session()  # student has no samples in this test
        self.client.force_login(self.student_user)
        live = self._face_data_url(self._pattern(7, variant=1))
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            response = self.client.post(reverse('attendance:verify_face'), {
                'token': generate_qr_token(session), 'face_image': live})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'no_registered_samples')

    def test_face_endpoint_prerequisites_and_permissions(self):
        self._register_faces()
        session = self.make_qr_session()
        token = generate_qr_token(session)
        live = self._face_data_url(self._pattern(7, variant=4))
        box = [(20, 20, 200, 200)]

        # Invalid token
        self.client.force_login(self.student_user)
        response = self.client.post(reverse('attendance:verify_face'), {
            'token': 'SA1.bad.bad.bad.bad', 'face_image': live})
        self.assertEqual(response.status_code, 400)

        # Not enrolled
        self.client.force_login(self.outsider_user)
        with patch('students.recognition.detect_faces', return_value=box):
            response = self.client.post(reverse('attendance:verify_face'), {
                'token': token, 'face_image': live})
        self.assertEqual(response.status_code, 403)

        # Faculty account without a student USN has no identity to verify
        self.client.force_login(self.faculty_user)
        response = self.client.post(reverse('attendance:verify_face'), {
            'token': token, 'face_image': live})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'identity_required')

        # CSRF enforced
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student_user)
        with patch('students.recognition.detect_faces', return_value=box):
            response = client.post(reverse('attendance:verify_face'), {
                'token': token, 'face_image': live})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    # -- final integration (mark PRESENT only if every check passes) -------------
    def _finalize_setup(self, session=None):
        """Valid inputs for a finalize attempt (QR + USN identity + face)."""
        self._register_faces()
        session = session or self.make_qr_session()
        token = generate_qr_token(session)
        self.client.force_login(self.student_user)
        payload = {
            'token': token,
            'face_image': self._face_data_url(self._pattern(7, variant=4)),
        }
        return session, token, None, payload, None

    def _post_finalize(self, payload, samples=None):
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            return self.client.post(reverse('attendance:finalize'), payload)

    def test_finalize_success_marks_present_and_updates_views(self):
        session, _token, _issued, payload, samples = self._finalize_setup()
        response = self._post_finalize(payload, samples)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['attendance_marked'])
        self.assertEqual(data['status'], 'PRESENT')
        self.assertIsNotNone(data['marked_at'])

        record = AttendanceRecord.objects.get(session=session)
        self.assertEqual(record.student, self.student)
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.method, AttendanceMethod.QR)
        self.assertEqual(record.marked_by, self.student_user)
        self.assertEqual(record.session.class_assignment.faculty, self.faculty)
        self.assertEqual(record.session.class_assignment.subject, self.subject)

        # Student statistics and faculty session counts update from the DB.
        dashboard = self.client.get(reverse('dashboard:student_dashboard'))
        self.assertEqual(dashboard.context['present_count'], 1)
        self.client.force_login(self.faculty_user)
        detail = self.client.get(reverse('faculty:session_detail', args=[session.pk]))
        self.assertEqual(detail.context['counts']['PRESENT'], 1)

    def test_finalize_second_attempt_is_already_recorded(self):
        session, _token, _issued, payload, samples = self._finalize_setup()
        # Record already exists (e.g. marked moments ago); challenge was
        # issued before that, mirroring the real sequential flow.
        AttendanceRecord.objects.create(
            session=session, student=self.student,
            status=AttendanceRecord.Status.PRESENT, method='QR')
        response = self._post_finalize(payload, samples)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['already_recorded'])
        self.assertFalse(response.json()['attendance_marked'])
        self.assertEqual(AttendanceRecord.objects.count(), 1)

    def test_finalize_without_identity_rejected(self):
        # Login is not required, but a USN identity is: a bare anonymous
        # finalize payload (no usn) cannot mark attendance.
        _s, _t, _i, payload, samples = self._finalize_setup()
        self.client.logout()
        response = Client().post(reverse('attendance:finalize'), payload)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'identity_required')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_finalize_inactive_profile_rejected(self):
        _s, _t, _i, payload, samples = self._finalize_setup()
        self.student.is_active = False
        self.student.save(update_fields=['is_active'])
        response = self._post_finalize(payload, samples)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'account_inactive')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_finalize_invalid_and_expired_tokens_rejected(self):
        _session, _token, _issued, payload, samples = self._finalize_setup()
        payload = {**payload, 'token': 'SA1.bad.bad.bad.bad'}
        response = self._post_finalize(payload, samples)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(AttendanceRecord.objects.count(), 0)

        expired = self.make_qr_session(expires_in_minutes=-5, start_time='08:00')
        response = self.client.post(reverse('attendance:finalize'), {
            'token': generate_qr_token(expired), 'challenge_id': 'x',
            'frames': '[]', 'latitude': self.INSIDE['latitude'],
            'longitude': self.INSIDE['longitude'], 'accuracy_meters': '20',
            'face_image': payload['face_image'],
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('expired', response.json()['error'])
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_finalize_closed_session_rejected(self):
        closed = self.make_qr_session(
            status=AttendanceSession.Status.COMPLETED, start_time='07:00')
        self.client.force_login(self.student_user)
        response = self.client.post(reverse('attendance:finalize'), {
            'token': generate_qr_token(closed), 'challenge_id': 'x',
            'frames': '[]', 'latitude': self.INSIDE['latitude'],
            'longitude': self.INSIDE['longitude'], 'accuracy_meters': '20',
            'face_image': 'x',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('closed', response.json()['error'])
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_finalize_not_enrolled_rejected(self):
        _s, token, _i, payload, _samples = self._finalize_setup()
        self.client.force_login(self.outsider_user)
        response = self.client.post(reverse('attendance:finalize'), payload)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'not_enrolled')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_finalize_does_not_require_location(self):
        # Live-location/GPS was removed: finalize succeeds with no
        # coordinates sent at all (and no college config in the DB).
        _s, _t, _i, payload, samples = self._finalize_setup()
        for key in ('latitude', 'longitude', 'accuracy_meters'):
            payload.pop(key, None)
        response = self._post_finalize(payload, samples)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['attendance_marked'])
        self.assertEqual(AttendanceRecord.objects.get().status,
                         AttendanceRecord.Status.PRESENT)

    def test_finalize_face_mismatch_rejected(self):
        _s, _t, _i, payload, samples = self._finalize_setup()
        payload = {**payload,
                   'face_image': self._face_data_url(self._pattern(999, variant=1))}
        response = self._post_finalize(payload, samples)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'face_mismatch')
        self.assertEqual(AttendanceRecord.objects.count(), 0)

    def test_faculty_close_finalizes_absent_students(self):
        session = self.make_qr_session(start_time='00:01')
        # Second enrolled student with no record.
        other_user = self.User.objects.create_user(
            username='student9', password=PASSWORD, role=self.User.Role.STUDENT)
        other = StudentProfile.objects.create(
            user=other_user, usn='1NT24CS009', department=self.dept, branch=self.branch)
        StudentEnrollment.objects.create(
            student=other, section=self.section, semester=self.sem3)
        AttendanceRecord.objects.create(
            session=session, student=self.student,
            status=AttendanceRecord.Status.PRESENT, method='QR')

        self.client.force_login(self.faculty_user)
        response = self.client.post(
            reverse('faculty:session_close', args=[session.pk]))
        self.assertRedirects(
            response, reverse('faculty:session_detail', args=[session.pk]),
            fetch_redirect_response=False)
        session.refresh_from_db()
        self.assertEqual(session.status, AttendanceSession.Status.COMPLETED)
        absent = AttendanceRecord.objects.get(session=session, student=other)
        self.assertEqual(absent.status, AttendanceRecord.Status.ABSENT)
        self.assertEqual(absent.marked_by, self.faculty_user)
        self.assertEqual(AttendanceRecord.objects.filter(session=session).count(), 2)

        # Re-closing is idempotent — no duplicates.
        self.client.post(reverse('faculty:session_close', args=[session.pk]))
        self.assertEqual(AttendanceRecord.objects.filter(session=session).count(), 2)

        # The absent student can no longer mark present in the closed session.
        self.client.force_login(other_user)
        response = self.client.post(reverse('attendance:finalize'), {
            'token': generate_qr_token(session), 'challenge_id': 'x',
            'frames': '[]', 'latitude': self.INSIDE['latitude'],
            'longitude': self.INSIDE['longitude'], 'accuracy_meters': '20',
            'face_image': 'x',
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AttendanceRecord.objects.filter(
            session=session, student=other,
            status=AttendanceRecord.Status.PRESENT).exists())

    def test_complete_application_journey(self):
        """Register -> login -> QR+GPS+face+liveness finalize -> close/absent
        -> HOD correction -> percentages -> CSV, all against the real DB."""
        from faculty.models import HODProfile

        journey = Client()
        face_samples = json.dumps([
            self._face_data_url(self._pattern(7, variant=v)) for v in (1, 2, 3, 4, 5)])
        with patch('students.face.detect_face_count', return_value=1):
            response = journey.post(reverse('students:register'), {
                'full_name': 'Journey Student', 'usn': '1nt24cs777',
                'email': 'journey@example.com', 'password': 'Xk9!mQ2vR8z',
                'branch': str(self.branch.pk), 'semester': str(self.sem3.pk),
                'section': str(self.section.pk), 'consent': 'on',
                'face_samples': face_samples,
            })
        self.assertRedirects(
            response, reverse('accounts:student_login'),
            fetch_redirect_response=False)
        journey_profile = StudentProfile.objects.get(usn='1NT24CS777')
        self.assertEqual(journey_profile.face_samples.count(), 5)
        self.assertTrue(journey_profile.enrollments.exists())

        response = journey.post(reverse('accounts:student_login'), {
            'username': '1NT24CS777', 'password': 'Xk9!mQ2vR8z'})
        self.assertRedirects(
            response, reverse('dashboard:student_dashboard'),
            fetch_redirect_response=False)

        session = self.make_qr_session(start_time='00:01')
        token = generate_qr_token(session)
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            response = journey.post(reverse('attendance:finalize'), {
                'token': token,
                'face_image': self._face_data_url(self._pattern(7, variant=4)),
            })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['attendance_marked'])
        self.assertEqual(AttendanceRecord.objects.get(
            session=session, student=journey_profile).status,
            AttendanceRecord.Status.PRESENT)

        self.client.force_login(self.faculty_user)
        self.client.post(reverse('faculty:session_close', args=[session.pk]))
        self.assertTrue(AttendanceRecord.objects.filter(
            session=session, student=self.student,
            status=AttendanceRecord.Status.ABSENT).exists())

        absent_record = AttendanceRecord.objects.get(
            session=session, student=self.student)
        self.client.force_login(self.student_user)
        self.client.post(
            reverse('attendance:correction_request', args=[absent_record.pk]), {
                'requested_status': 'PRESENT',
                'reason': 'I was present in class but my scan failed earlier today.',
            })
        hod_user = self.User.objects.create_user(
            username='hodjourney', password=PASSWORD, role=self.User.Role.HOD)
        HODProfile.objects.create(user=hod_user, department=self.dept)
        correction = AttendanceCorrectionRequest.objects.get(record=absent_record)
        self.client.force_login(hod_user)
        self.client.post(
            reverse('faculty:hod_correction_approve', args=[correction.pk]), {})
        absent_record.refresh_from_db()
        self.assertEqual(absent_record.status, AttendanceRecord.Status.PRESENT)

        self.client.force_login(journey_profile.user)
        response = self.client.get(reverse('dashboard:student_dashboard'))
        self.assertEqual(response.context['finalized_conducted'], 1)
        self.assertEqual(response.context['classes_attended'], 1)
        self.assertEqual(response.context['overall_percentage'], 100.0)

        self.client.force_login(self.faculty_user)
        response = self.client.get(reverse('faculty:export_csv'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('1NT24CS777', response.content.decode())

    def test_direct_scan_page_asks_name_and_captures_face(self):
        session = self.make_qr_session()
        token = generate_qr_token(session)
        self.client.force_login(self.student_user)
        response = self.client.get(self.scan_url(token))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'directUsnInput')
        self.assertContains(response, 'directFaceVideo')
        self.assertContains(response, 'scan_direct_face.js')
        self.assertContains(response, 'data-expected-name')

        # Scanner page has the same name gate before face capture.
        response = self.client.get(reverse('attendance:scanner'))
        self.assertContains(response, 'identityUsnInput')
        self.assertContains(response, 'verifyIdentityBtn')

        # Non-enrolled students do not get the capture interface.
        self.client.force_login(self.outsider_user)
        response = self.client.get(self.scan_url(token))
        self.assertContains(response, 'not enrolled')
        self.assertNotContains(response, 'directUsnInput')

    def test_public_identify_usn_only(self):
        session = self.make_qr_session()
        token = generate_qr_token(session)
        url = reverse('attendance:identify', kwargs={'token': token})
        anon = Client()

        # Unknown USN gets one generic message.
        response = anon.post(url, {'usn': '9ZZ99ZZ999'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()['error'], 'Student not found. Please check your USN.')

        # USN alone (case-insensitive, no name needed) identifies.
        response = anon.post(url, {'usn': self.student.usn.lower()})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['identified'])
        self.assertEqual(response.json()['usn'], self.student.usn)

    def test_public_no_login_complete_finalize(self):
        self._register_faces()
        session = self.make_qr_session()
        token = generate_qr_token(session)
        anon = Client()
        usn = self.student.usn

        # Face (public, by USN; no GPS/location step anymore)
        live = self._face_data_url(self._pattern(7, variant=4))
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            response = anon.post(reverse('attendance:verify_face'), {
                'token': token, 'usn': usn, 'face_image': live})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['face_verified'])

        # Finalize, all without any login session (and no GPS/liveness).
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            response = anon.post(reverse('attendance:finalize'), {
                'token': token, 'usn': usn, 'face_image': live,
            })
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['attendance_marked'])
        record = AttendanceRecord.objects.get(session=session)
        self.assertEqual(record.student, self.student)
        self.assertEqual(record.marked_by, self.student_user)

    def test_public_face_mismatch_creates_no_record(self):
        self._register_faces()
        session = self.make_qr_session()
        token = generate_qr_token(session)
        other_face = self._face_data_url(self._pattern(999, variant=1))
        with patch('students.recognition.detect_faces',
                   return_value=[(20, 20, 200, 200)]):
            response = Client().post(reverse('attendance:verify_face'), {
                'token': token, 'usn': self.student.usn,
                'face_image': other_face})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'face_mismatch')
        self.assertEqual(AttendanceRecord.objects.count(), 0)
