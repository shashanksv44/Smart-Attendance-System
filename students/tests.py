import base64
import io
import json
import random
from datetime import timedelta
from unittest.mock import patch

import hashlib

import cv2
import numpy as np
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image, ImageDraw

from academics.models import Branch, Department, Section, Semester

from .models import StudentEnrollment, StudentFaceSample, StudentProfile

PASSWORD = 'SmartStudent123!'


def make_jpeg_bytes(seed=1, blank=False):
    img = Image.new('RGB', (320, 240), (30 + seed * 25, 60, 90))
    if not blank:
        draw = ImageDraw.Draw(img)
        rng = random.Random(seed)
        for _ in range(120):
            x, y = rng.randint(0, 300), rng.randint(0, 220)
            draw.rectangle([x, y, x + rng.randint(2, 18), y + rng.randint(2, 18)],
                           fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)))
        draw.ellipse([110, 60, 210, 180], fill=(220, 180, 140))
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=85)
    return buf.getvalue()


def data_url(seed=1, blank=False):
    return 'data:image/jpeg;base64,' + base64.b64encode(make_jpeg_bytes(seed, blank)).decode()


class StudentRegistrationTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.department = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.department, name='Computer Science', code='CSE'
        )
        self.other_branch = Branch.objects.create(
            department=self.department, name='AI & ML', code='AIML'
        )
        self.semester = Semester.objects.create(semester_number=3, academic_year='2026-27')
        self.other_semester = Semester.objects.create(semester_number=4, academic_year='2026-27')
        self.section = Section.objects.create(
            branch=self.branch, semester=self.semester, name='A'
        )
        self.other_section = Section.objects.create(
            branch=self.other_branch, semester=self.semester, name='A'
        )
        self.register_url = reverse('students:register')

    # -- helpers --------------------------------------------------------------
    def payload(self, **overrides):
        data = {
            'full_name': 'Asha Rao',
            'usn': '1nt24cs001',
            'email': 'Asha@Example.com',
            'password': PASSWORD,
            'branch': str(self.branch.pk),
            'semester': str(self.semester.pk),
            'section': str(self.section.pk),
            'consent': 'on',
            'face_samples': json.dumps([data_url(i) for i in range(1, 6)]),
        }
        data.update(overrides)
        return data

    def post_registration(self, mock_faces=1, client=None, **overrides):
        client = client or self.client
        data = self.payload(**overrides)
        if mock_faces is None:
            return client.post(self.register_url, data)
        with patch('students.face.detect_face_count', return_value=mock_faces):
            return client.post(self.register_url, data)

    # -- page -------------------------------------------------------------------
    def test_registration_page_has_live_capture_and_no_upload(self):
        response = self.client.get(self.register_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="cameraVideo"')
        self.assertContains(response, 'id="captureCanvas"')
        self.assertContains(response, 'Capture Sample')
        self.assertContains(response, 'id_face_samples')
        self.assertContains(response, '@mediapipe/face_detection')
        self.assertNotContains(response, 'type="file"')

    # -- happy path --------------------------------------------------------------
    def test_successful_registration_links_everything_and_redirects_to_login(self):
        response = self.post_registration()
        self.assertRedirects(
            response, reverse('accounts:student_login'), fetch_redirect_response=False
        )
        self.assertNotIn('_auth_user_id', self.client.session)  # no auto-login

        user = self.User.objects.get(username='1NT24CS001')
        self.assertEqual(user.role, self.User.Role.STUDENT)
        self.assertEqual(user.email, 'asha@example.com')
        self.assertEqual(user.get_full_name(), 'Asha Rao')
        self.assertTrue(user.check_password(PASSWORD))

        profile = user.student_profile
        self.assertEqual(profile.usn, '1NT24CS001')
        self.assertEqual(profile.department, self.department)
        self.assertEqual(profile.branch, self.branch)
        self.assertEqual(profile.current_semester, self.semester)

        enrollment = StudentEnrollment.objects.get(student=profile)
        self.assertEqual(enrollment.section, self.section)
        self.assertEqual(enrollment.semester, self.semester)

        samples = list(profile.face_samples.all())
        self.assertEqual(len(samples), 5)
        self.assertEqual(len({s.image_hash for s in samples}), 5)
        for sample in samples:
            self.assertTrue(sample.consent_given)
            self.assertEqual((sample.width, sample.height), (320, 240))
            self.assertEqual(bytes(sample.image_data)[:2], b'\xff\xd8')  # JPEG magic

    def test_single_name_registration_accepted(self):
        response = self.post_registration(
            full_name='Asha', email='single@example.com', usn='1NT24CS003')
        self.assertRedirects(
            response, reverse('accounts:student_login'),
            fetch_redirect_response=False)
        user = self.User.objects.get(username='1NT24CS003')
        self.assertEqual(user.first_name, 'Asha')
        self.assertEqual(user.last_name, '')

    def test_registered_student_can_login_with_usn(self):
        self.post_registration()
        response = self.client.post(
            reverse('accounts:student_login'),
            {'username': '1NT24CS001', 'password': PASSWORD},
        )
        self.assertRedirects(
            response, reverse('dashboard:student_dashboard'),
            fetch_redirect_response=False,
        )

    # -- validation ---------------------------------------------------------------
    def test_duplicate_usn_rejected(self):
        self.post_registration()
        response = self.post_registration(
            client=Client(), email='other@example.com', full_name='Other Student'
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'already registered')
        self.assertEqual(self.User.objects.count(), 1)
        self.assertEqual(StudentFaceSample.objects.count(), 5)

    def test_duplicate_email_rejected(self):
        self.post_registration()
        response = self.post_registration(
            client=Client(), usn='1NT24CS002', email='ASHA@example.com'
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'e-mail already exists')
        self.assertEqual(self.User.objects.count(), 1)

    def test_invalid_email_rejected(self):
        response = self.post_registration(email='not-an-email')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.User.objects.count(), 0)

    def test_weak_password_rejected(self):
        response = self.post_registration(password='12345678')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.User.objects.count(), 0)

    def test_section_must_belong_to_branch_and_semester(self):
        response = self.post_registration(section=str(self.other_section.pk))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Section does not belong to the selected branch.')
        self.assertEqual(self.User.objects.count(), 0)
        self.assertFalse(StudentProfile.objects.exists())

    def test_consent_is_required(self):
        data = self.payload()
        del data['consent']
        with patch('students.face.detect_face_count', return_value=1):
            response = self.client.post(self.register_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.User.objects.count(), 0)

    def test_csrf_enforced(self):
        client = Client(enforce_csrf_checks=True)
        response = self.post_registration(client=client)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.User.objects.count(), 0)

    # -- face samples ---------------------------------------------------------------
    def test_too_few_face_samples_rejected(self):
        response = self.post_registration(
            face_samples=json.dumps([data_url(i) for i in range(1, 5)])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please capture exactly 5 face samples')
        self.assertEqual(self.User.objects.count(), 0)

    def test_duplicate_frames_rejected(self):
        same = data_url(1)
        response = self.post_registration(face_samples=json.dumps([same] * 5))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Duplicate face samples are not allowed')
        self.assertEqual(self.User.objects.count(), 0)

    def test_uploaded_photograph_is_not_accepted(self):
        data = self.payload()
        del data['face_samples']  # an upload instead of live frames
        data['photo'] = SimpleUploadedFile(
            'photo.jpg', make_jpeg_bytes(3), content_type='image/jpeg'
        )
        with patch('students.face.detect_face_count', return_value=1):
            response = self.client.post(self.register_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please capture exactly 5 face samples')
        self.assertEqual(self.User.objects.count(), 0)
        self.assertEqual(StudentFaceSample.objects.count(), 0)

    def test_frames_without_a_face_rejected_by_server(self):
        blanks = json.dumps([data_url(i, blank=True) for i in range(1, 6)])
        response = self.post_registration(mock_faces=None, face_samples=blanks)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'A face could not be detected')
        self.assertEqual(self.User.objects.count(), 0)

    def test_non_image_frame_data_rejected(self):
        junk = 'data:image/jpeg;base64,' + base64.b64encode(b'not an image').decode()
        response = self.post_registration(face_samples=json.dumps([junk] * 5))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.User.objects.count(), 0)


class AdminEnrollmentManagementTests(TestCase):
    """Assigning/reassigning students to classes (admin only)."""

    def setUp(self):
        self.User = get_user_model()
        self.cse = Department.objects.create(name='Computer Science', code='CSE')
        self.ece = Department.objects.create(
            name='Electronics & Communication', code='ECE')
        self.cse_branch = Branch.objects.create(
            department=self.cse, name='Computer Science', code='CSE')
        self.ece_branch = Branch.objects.create(
            department=self.ece, name='Electronics', code='ECE')
        self.semester = Semester.objects.create(
            semester_number=3, academic_year='2026-27')
        self.section_a = Section.objects.create(
            branch=self.cse_branch, semester=self.semester, name='A')
        self.section_b = Section.objects.create(
            branch=self.cse_branch, semester=self.semester, name='B')
        self.ece_section = Section.objects.create(
            branch=self.ece_branch, semester=self.semester, name='A')

        self.admin = self.User.objects.create_user(
            username='admin1', password='SmartAttend123!', role=self.User.Role.ADMIN)
        self.student_user = self.User.objects.create_user(
            username='student1', password='SmartAttend123!',
            role=self.User.Role.STUDENT, first_name='Asha')
        self.faculty_user = self.User.objects.create_user(
            username='faculty1', password='SmartAttend123!',
            role=self.User.Role.FACULTY)
        self.profile = StudentProfile.objects.create(
            user=self.student_user, usn='1NT24CS001', department=self.cse,
            branch=self.cse_branch, current_semester=self.semester)
        self.client.force_login(self.admin)

    def payload(self, **overrides):
        data = {
            'student': str(self.profile.pk), 'section': str(self.section_a.pk),
            'semester': str(self.semester.pk), 'is_active': 'on'}
        data.update(overrides)
        return data

    def test_admin_assigns_student_to_class(self):
        response = self.client.post(
            reverse('students:enrollment_create'), self.payload())
        self.assertRedirects(response, reverse('students:enrollment_list'))
        enrollment = StudentEnrollment.objects.get(student=self.profile)
        self.assertEqual(enrollment.section, self.section_a)

    def test_admin_reassigns_and_deactivates(self):
        enrollment = StudentEnrollment.objects.create(
            student=self.profile, section=self.section_a, semester=self.semester)
        response = self.client.post(
            reverse('students:enrollment_edit', args=[enrollment.pk]),
            self.payload(section=str(self.section_b.pk)))
        self.assertRedirects(response, reverse('students:enrollment_list'))
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.section, self.section_b)

        self.client.post(reverse('students:enrollment_toggle_active', args=[enrollment.pk]))
        enrollment.refresh_from_db()
        self.assertFalse(enrollment.is_active)

    def test_mismatched_section_rejected(self):
        response = self.client.post(
            reverse('students:enrollment_create'),
            self.payload(section=str(self.ece_section.pk)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Section branch must match')
        self.assertFalse(StudentEnrollment.objects.exists())

    def test_enrollment_search_filter_sort(self):
        StudentEnrollment.objects.create(
            student=self.profile, section=self.section_a, semester=self.semester)
        other_user = self.User.objects.create_user(
            username='student2', password='SmartAttend123!',
            role=self.User.Role.STUDENT, first_name='Zed')
        other = StudentProfile.objects.create(
            user=other_user, usn='1NT24EC001', department=self.ece,
            branch=self.ece_branch)
        StudentEnrollment.objects.create(
            student=other, section=self.ece_section, semester=self.semester)

        response = self.client.get(
            reverse('students:enrollment_list'), {'q': '1NT24CS001'})
        self.assertEqual(
            [e.student.usn for e in response.context['page_obj']], ['1NT24CS001'])

        response = self.client.get(
            reverse('students:enrollment_list'),
            {'department': str(self.ece.pk)})
        self.assertEqual(
            [e.student.usn for e in response.context['page_obj']], ['1NT24EC001'])

        response = self.client.get(
            reverse('students:enrollment_list'), {'sort': 'student', 'dir': 'desc'})
        usns = [e.student.usn for e in response.context['page_obj']]
        self.assertEqual(usns, sorted(usns, reverse=True))

    def test_only_admin_manages_enrollments(self):
        enrollment = StudentEnrollment.objects.create(
            student=self.profile, section=self.section_a, semester=self.semester)
        urls = [
            reverse('students:enrollment_list'),
            reverse('students:enrollment_create'),
            reverse('students:enrollment_edit', args=[enrollment.pk]),
            reverse('students:enrollment_toggle_active', args=[enrollment.pk]),
        ]
        for user in (self.student_user, self.faculty_user):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                for url in urls:
                    self.assertEqual(self.client.get(url).status_code, 403, url)
                response = self.client.post(
                    reverse('students:enrollment_toggle_active', args=[enrollment.pk]))
                self.assertEqual(response.status_code, 403)
                self.client.logout()
        enrollment.refresh_from_db()
        self.assertTrue(enrollment.is_active)

    def test_anonymous_redirected_to_admin_login(self):
        self.client.logout()
        response = self.client.get(reverse('students:enrollment_list'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:admin_login'), response.url)


@override_settings(FACE_RECOGNIZER_BACKEND='lbph')
class FaceRecognitionServiceTests(TestCase):
    """Independent tests of students.recognition (real LBPH training
    and prediction). The Haar detector is stubbed to a fixed box for
    the synthetic textured patterns; one test exercises the real
    detector on a blank frame. No result is ever stubbed."""

    def setUp(self):
        self.User = get_user_model()
        self.dept = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.dept, name='Computer Science', code='CSE')
        self.user = self.User.objects.create_user(
            username='student1', password='SmartAttend123!',
            role=self.User.Role.STUDENT)
        self.profile = StudentProfile.objects.create(
            user=self.user, usn='1NT24CS001', department=self.dept,
            branch=self.branch)

    # -- helpers ---------------------------------------------------------------
    @staticmethod
    def pattern(seed, variant=0, size=240):
        # Seed-specific per-cell stripe orientations inside the detected
        # crop (20..220) — the "identity" LBPH histograms measure. A
        # variant only adds small noise/brightness, like a new photo
        # of the same person under slightly different light.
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
    def jpeg(img):
        ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        assert ok
        return bytes(buf.tobytes())

    def register_samples(self, seed=7, variants=(1, 2, 3)):
        for v in variants:
            data = self.jpeg(self.pattern(seed, v))
            StudentFaceSample.objects.create(
                student=self.profile, image_data=data,
                image_hash=hashlib.sha256(data).hexdigest(),
                width=240, height=240, consent_given=True)

    @staticmethod
    def one_face(_gray):
        return [(20, 20, 200, 200)]

    # -- genuine match / mismatch --------------------------------------------------
    def test_genuine_match_for_same_person_variant(self):
        self.register_samples()
        from .recognition import verify_student_face

        with patch('students.recognition.detect_faces', side_effect=self.one_face):
            result = verify_student_face(
                self.profile, self.jpeg(self.pattern(7, variant=4)))
        self.assertTrue(result.matched)
        self.assertEqual(result.samples_used, 3)
        self.assertLessEqual(result.distance, result.threshold)

    def test_genuine_mismatch_for_other_person(self):
        self.register_samples()
        from .recognition import verify_student_face

        with patch('students.recognition.detect_faces', side_effect=self.one_face):
            result = verify_student_face(
                self.profile, self.jpeg(self.pattern(12345, variant=1)))
        self.assertFalse(result.matched)
        self.assertGreater(result.distance, result.threshold)

    def test_impostor_close_to_one_outlier_sample_still_rejected(self):
        # Registered set contains one outlier sample matching the
        # impostor; nearest-sample matching would wrongly accept, the
        # median across samples must reject.
        self.register_samples(seed=7, variants=(1, 2))
        outlier = self.jpeg(self.pattern(999, variant=1))
        StudentFaceSample.objects.create(
            student=self.profile, image_data=outlier,
            image_hash=hashlib.sha256(outlier).hexdigest(),
            width=240, height=240, consent_given=True)
        from .recognition import verify_student_face

        with patch('students.recognition.detect_faces', side_effect=self.one_face):
            result = verify_student_face(
                self.profile, self.jpeg(self.pattern(999, variant=4)))
        self.assertFalse(result.matched)
        self.assertGreater(result.distance, result.threshold)

    def test_threshold_is_configurable(self):
        self.register_samples()
        from .recognition import verify_student_face

        live = self.jpeg(self.pattern(7, variant=4))
        with patch('students.recognition.detect_faces', side_effect=self.one_face):
            with override_settings(FACE_RECOGNITION_THRESHOLD=0.0):
                self.assertFalse(verify_student_face(self.profile, live).matched)
            with override_settings(FACE_RECOGNITION_THRESHOLD=100000.0):
                other = self.jpeg(self.pattern(12345, variant=1))
                self.assertTrue(verify_student_face(self.profile, other).matched)

    # -- failure modes (never a dummy success) ----------------------------------------
    def test_no_registered_samples_never_matches(self):
        from .recognition import FaceRecognitionError, verify_student_face

        with patch('students.recognition.detect_faces', side_effect=self.one_face):
            with self.assertRaises(FaceRecognitionError) as ctx:
                verify_student_face(self.profile, self.jpeg(self.pattern(7, 1)))
        self.assertEqual(ctx.exception.code, 'no_registered_samples')

    def test_no_face_in_live_frame_rejected(self):
        self.register_samples()
        from .recognition import FaceRecognitionError, verify_student_face

        with patch('students.recognition.detect_faces', return_value=[]):
            with self.assertRaises(FaceRecognitionError) as ctx:
                verify_student_face(self.profile, self.jpeg(self.pattern(7, 1)))
        self.assertEqual(ctx.exception.code, 'no_face_detected')

    def test_multiple_faces_rejected(self):
        self.register_samples()
        from .recognition import FaceRecognitionError, verify_student_face

        with patch('students.recognition.detect_faces',
                   return_value=[(0, 0, 200, 200), (10, 10, 100, 100)]):
            with self.assertRaises(FaceRecognitionError) as ctx:
                verify_student_face(self.profile, self.jpeg(self.pattern(7, 1)))
        self.assertEqual(ctx.exception.code, 'multiple_faces')

    def test_blurry_live_frame_rejected_as_poor_quality(self):
        self.register_samples()
        from .recognition import FaceRecognitionError, verify_student_face

        blurry = cv2.GaussianBlur(self.pattern(7, 1), (31, 31), 8)
        with patch('students.recognition.detect_faces', side_effect=self.one_face):
            with self.assertRaises(FaceRecognitionError) as ctx:
                verify_student_face(self.profile, self.jpeg(blurry))
        self.assertEqual(ctx.exception.code, 'poor_quality')

    def test_real_detector_rejects_blank_frame(self):
        # No detector stub: the genuine Haar cascade finds no face here.
        self.register_samples()
        from .recognition import FaceRecognitionError, verify_student_face

        blank = np.full((240, 240), 128, dtype=np.uint8)
        with self.assertRaises(FaceRecognitionError) as ctx:
            verify_student_face(self.profile, self.jpeg(blank))
        self.assertEqual(ctx.exception.code, 'no_face_detected')

    def test_invalid_live_image_rejected(self):
        self.register_samples()
        from .recognition import FaceRecognitionError, verify_student_face

        with self.assertRaises(FaceRecognitionError) as ctx:
            verify_student_face(self.profile, b'not an image at all' * 100)
        self.assertEqual(ctx.exception.code, 'invalid_image')

    def test_corrupt_registered_sample_is_skipped(self):
        self.register_samples()
        corrupt = b'x' * 5000
        StudentFaceSample.objects.create(
            student=self.profile, image_data=corrupt,
            image_hash=hashlib.sha256(corrupt).hexdigest(),
            width=240, height=240, consent_given=True)
        from .recognition import verify_student_face

        with patch('students.recognition.detect_faces', side_effect=self.one_face):
            result = verify_student_face(
                self.profile, self.jpeg(self.pattern(7, variant=4)))
        self.assertTrue(result.matched)
        self.assertEqual(result.samples_used, 3)


class SFaceMatchingLogicTests(TestCase):
    def test_median_similarity_decision(self):
        from .recognition import _median_similarity_match

        with override_settings(FACE_SIMILARITY_THRESHOLD=0.40):
            matched, median, _thr = _median_similarity_match([0.9, 0.85, 0.2])
            self.assertTrue(matched)
            self.assertAlmostEqual(median, 0.85)
            matched, median, _thr = _median_similarity_match([0.1, 0.2, 0.39])
            self.assertFalse(matched)
        with override_settings(FACE_SIMILARITY_THRESHOLD=0.95):
            matched, _median, _thr = _median_similarity_match([0.9, 0.92])
            self.assertFalse(matched)


