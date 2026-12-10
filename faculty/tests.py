import re
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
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
from attendance.models import (
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSession,
)
from students.models import StudentEnrollment, StudentProfile

from .models import FacultyProfile, HODProfile

PASSWORD = 'SmartAttend123!'


class AdminFacultyHODManagementTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.cse = Department.objects.create(name='Computer Science', code='CSE')
        self.ece = Department.objects.create(
            name='Electronics & Communication', code='ECE')
        self.branch = Branch.objects.create(
            department=self.cse, name='Computer Science', code='CSE')

        def make(username, role):
            return self.User.objects.create_user(
                username=username, password=PASSWORD, role=role)

        self.admin = make('admin1', self.User.Role.ADMIN)
        self.users = {
            'STUDENT': make('student1', self.User.Role.STUDENT),
            'FACULTY': make('faculty1', self.User.Role.FACULTY),
            'HOD': make('hod1', self.User.Role.HOD),
        }
        self.client.force_login(self.admin)

    # -- helpers ---------------------------------------------------------------
    def faculty_payload(self, **overrides):
        data = {
            'first_name': 'Meena', 'last_name': 'Kumar', 'username': 'meena.k',
            'email': 'meena@example.com', 'password': PASSWORD,
            'faculty_id': '', 'department': str(self.cse.pk),
            'designation': 'Assistant Professor', 'qualification': 'M.Tech',
            'phone': '', 'date_of_joining': '', 'is_active': 'on',
        }
        data.update(overrides)
        return data

    def hod_payload(self, **overrides):
        data = {
            'first_name': 'Ravi', 'last_name': 'Shankar', 'username': 'ravi.s',
            'email': 'ravi@example.com', 'password': PASSWORD,
            'department': str(self.cse.pk), 'appointed_date': '2026-01-05',
            'phone': '', 'is_active': 'on',
        }
        data.update(overrides)
        return data

    def make_faculty(self, username='prof1', faculty_id='FAC100',
                     first_name='Alice', department=None):
        user = self.User.objects.create_user(
            username=username, password=PASSWORD,
            role=self.User.Role.FACULTY, first_name=first_name,
            email=f'{username}@example.com')
        return FacultyProfile.objects.create(
            user=user, faculty_id=faculty_id,
            department=department or self.cse)

    # -- faculty create / ID generation -----------------------------------------
    def test_create_faculty_generates_unique_faculty_id(self):
        response = self.client.post(reverse('faculty:create'), self.faculty_payload())
        self.assertRedirects(response, reverse('faculty:manage_list'))
        profile = FacultyProfile.objects.get(user__username='meena.k')
        self.assertRegex(profile.faculty_id, rf'^FAC{timezone.localdate().year}\d{{4}}$')
        self.assertEqual(profile.user.role, self.User.Role.FACULTY)

        self.client.post(reverse('faculty:create'), self.faculty_payload(
            username='second.f', email='second@example.com', first_name='Second'))
        second = FacultyProfile.objects.get(user__username='second.f')
        self.assertNotEqual(profile.faculty_id, second.faculty_id)

    def test_created_faculty_can_login(self):
        self.client.post(reverse('faculty:create'), self.faculty_payload())
        client = Client()
        response = client.post(reverse('accounts:faculty_login'), {
            'username': 'meena.k', 'password': PASSWORD})
        self.assertRedirects(
            response, reverse('dashboard:faculty_dashboard'),
            fetch_redirect_response=False)

    def test_duplicate_manual_faculty_id_rejected(self):
        self.make_faculty(faculty_id='FAC100')
        response = self.client.post(
            reverse('faculty:create'), self.faculty_payload(faculty_id='FAC100'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'already in use')
        self.assertEqual(FacultyProfile.objects.count(), 1)

    # -- faculty edit / deactivate ------------------------------------------------
    def test_edit_faculty_details(self):
        profile = self.make_faculty()
        response = self.client.post(reverse('faculty:edit', args=[profile.pk]), {
            'first_name': 'Alicia', 'last_name': 'Gomez', 'username': 'prof1',
            'email': 'alicia@example.com', 'password': '', 'faculty_id': 'FAC100',
            'department': str(self.ece.pk), 'designation': 'Professor',
            'qualification': 'PhD', 'phone': '9876543210',
            'date_of_joining': '', 'is_active': 'on',
        })
        self.assertRedirects(response, reverse('faculty:manage_list'))
        profile.refresh_from_db()
        self.assertEqual(profile.user.first_name, 'Alicia')
        self.assertEqual(profile.user.email, 'alicia@example.com')
        self.assertEqual(profile.department, self.ece)
        self.assertEqual(profile.designation, 'Professor')

    def test_deactivate_and_reactivate_faculty(self):
        profile = self.make_faculty()
        self.client.post(reverse('faculty:toggle_active', args=[profile.pk]))
        profile.refresh_from_db()
        self.assertFalse(profile.is_active)
        self.assertFalse(profile.user.is_active)

        client = Client()  # deactivated users cannot log in
        response = client.post(reverse('accounts:faculty_login'), {
            'username': 'prof1', 'password': PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', client.session)

        self.client.post(reverse('faculty:toggle_active', args=[profile.pk]))
        profile.refresh_from_db()
        self.assertTrue(profile.is_active)
        self.assertTrue(profile.user.is_active)

    def test_toggle_active_requires_post(self):
        profile = self.make_faculty()
        response = self.client.get(reverse('faculty:toggle_active', args=[profile.pk]))
        self.assertEqual(response.status_code, 405)
        profile.refresh_from_db()
        self.assertTrue(profile.is_active)

    # -- HOD ----------------------------------------------------------------------
    def test_create_hod_account_and_login(self):
        response = self.client.post(reverse('faculty:hod_create'), self.hod_payload())
        self.assertRedirects(response, reverse('faculty:hod_manage_list'))
        profile = HODProfile.objects.get(user__username='ravi.s')
        self.assertEqual(profile.user.role, self.User.Role.HOD)
        self.assertEqual(profile.department, self.cse)

        client = Client()
        response = client.post(reverse('accounts:hod_login'), {
            'username': 'ravi.s', 'password': PASSWORD})
        self.assertRedirects(
            response, reverse('dashboard:hod_dashboard'),
            fetch_redirect_response=False)

    def test_second_hod_for_same_department_rejected(self):
        self.client.post(reverse('faculty:hod_create'), self.hod_payload())
        response = self.client.post(reverse('faculty:hod_create'), self.hod_payload(
            username='other.hod', email='other@example.com'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'already has an HOD')
        self.assertEqual(HODProfile.objects.count(), 1)

    def test_edit_hod_department(self):
        self.client.post(reverse('faculty:hod_create'), self.hod_payload())
        profile = HODProfile.objects.get(user__username='ravi.s')
        response = self.client.post(reverse('faculty:hod_edit', args=[profile.pk]), {
            'first_name': 'Ravi', 'last_name': 'Shankar', 'username': 'ravi.s',
            'email': 'ravi@example.com', 'password': '',
            'department': str(self.ece.pk), 'appointed_date': '2026-02-01',
            'phone': '', 'is_active': 'on',
        })
        self.assertRedirects(response, reverse('faculty:hod_manage_list'))
        profile.refresh_from_db()
        self.assertEqual(profile.department, self.ece)

    # -- search / filter / sort ------------------------------------------------------
    def test_faculty_list_search_filter_sort(self):
        self.make_faculty(username='alice', faculty_id='FAC101', first_name='Alice')
        self.make_faculty(username='zara', faculty_id='FAC102', first_name='Zara',
                          department=self.ece)

        response = self.client.get(reverse('faculty:manage_list'), {'q': 'Alice'})
        self.assertEqual([f.faculty_id for f in response.context['page_obj']], ['FAC101'])

        response = self.client.get(
            reverse('faculty:manage_list'), {'department': str(self.ece.pk)})
        self.assertEqual([f.faculty_id for f in response.context['page_obj']], ['FAC102'])

        response = self.client.get(
            reverse('faculty:manage_list'), {'sort': 'name', 'dir': 'desc'})
        names = [f.user.first_name for f in response.context['page_obj']]
        self.assertEqual(names, sorted(names, reverse=True))

        response = self.client.get(
            reverse('faculty:manage_list'), {'sort': 'bogus;drop', 'dir': 'up'})
        self.assertEqual(response.status_code, 200)  # invalid sort falls back safely

    # -- permissions ---------------------------------------------------------------------
    def test_only_admin_can_manage_faculty_and_hod(self):
        profile = self.make_faculty()
        hod_profile = HODProfile.objects.create(
            user=self.users['HOD'], department=self.cse)
        urls = [
            reverse('faculty:manage_list'), reverse('faculty:create'),
            reverse('faculty:edit', args=[profile.pk]),
            reverse('faculty:toggle_active', args=[profile.pk]),
            reverse('faculty:hod_manage_list'), reverse('faculty:hod_create'),
            reverse('faculty:hod_edit', args=[hod_profile.pk]),
        ]
        for role, user in self.users.items():
            with self.subTest(role=role):
                self.client.force_login(user)
                for url in urls:
                    self.assertEqual(self.client.get(url).status_code, 403, url)
                # POSTs must also be denied, with no state change
                response = self.client.post(reverse('faculty:create'), self.faculty_payload())
                self.assertEqual(response.status_code, 403)
                response = self.client.post(
                    reverse('faculty:toggle_active', args=[profile.pk]))
                self.assertEqual(response.status_code, 403)
                self.client.logout()
        self.assertTrue(FacultyProfile.objects.get(pk=profile.pk).is_active)
        self.assertFalse(FacultyProfile.objects.filter(user__username='meena.k').exists())

    def test_anonymous_redirected_to_admin_login(self):
        self.client.logout()
        for url_name in ('faculty:manage_list', 'faculty:create', 'faculty:hod_manage_list'):
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse('accounts:admin_login'), response.url)


class FacultyDashboardSessionTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.dept = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.dept, name='Computer Science', code='CSE')
        self.sem3 = Semester.objects.create(semester_number=3, academic_year='2026-27')
        self.sem4 = Semester.objects.create(semester_number=4, academic_year='2026-27')
        self.section_a = Section.objects.create(
            branch=self.branch, semester=self.sem3, name='A')
        self.section_b4 = Section.objects.create(
            branch=self.branch, semester=self.sem4, name='B')
        self.subject301 = Subject.objects.create(
            code='CS301', name='Database Systems', department=self.dept,
            semester_number=3)
        self.subject401 = Subject.objects.create(
            code='CS401', name='Advanced Databases', department=self.dept,
            semester_number=4)

        def make(username, role, first_name=''):
            return self.User.objects.create_user(
                username=username, password=PASSWORD, role=role,
                first_name=first_name, email=f'{username}@example.com')

        self.admin = make('admin1', self.User.Role.ADMIN)
        self.student_user = make('student1', self.User.Role.STUDENT, 'Asha')
        self.faculty_user = make('faculty1', self.User.Role.FACULTY, 'Meena')
        self.other_faculty_user = make('faculty2', self.User.Role.FACULTY, 'Omar')
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user, faculty_id='FAC001', department=self.dept)
        self.other_faculty = FacultyProfile.objects.create(
            user=self.other_faculty_user, faculty_id='FAC002', department=self.dept)
        self.assignment = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject301, section=self.section_a)
        self.assignment401 = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject401, section=self.section_b4)

        self.students = []
        for i, name in enumerate(('Asha', 'Bala'), start=1):
            user = self.student_user if i == 1 else make(
                f'student{i}', self.User.Role.STUDENT, name)
            profile = StudentProfile.objects.create(
                user=user, usn=f'1NT24CS00{i}', department=self.dept,
                branch=self.branch)
            StudentEnrollment.objects.create(
                student=profile, section=self.section_a, semester=self.sem3)
            StudentEnrollment.objects.create(
                student=profile, section=self.section_b4, semester=self.sem4)
            self.students.append(profile)

        self.old_session = AttendanceSession.objects.create(
            class_assignment=self.assignment, conducted_by=self.faculty,
            date='2026-12-01', start_time='09:00', end_time='10:00',
            status=AttendanceSession.Status.COMPLETED, topic='ER Models')
        AttendanceRecord.objects.create(
            session=self.old_session, student=self.students[0],
            status=AttendanceRecord.Status.PRESENT, marked_by=self.faculty_user)
        AttendanceRecord.objects.create(
            session=self.old_session, student=self.students[1],
            status=AttendanceRecord.Status.ABSENT, marked_by=self.faculty_user)
        self.client.force_login(self.faculty_user)

    # -- helpers ---------------------------------------------------------------
    def start_payload(self, **overrides):
        start_dt = timezone.localtime() - timedelta(minutes=5)
        data = {
            'subject': str(self.subject301.pk), 'branch': str(self.branch.pk),
            'semester': str(self.sem3.pk), 'section': str(self.section_a.pk),
            'date': start_dt.date().isoformat(),
            'start_time': start_dt.strftime('%H:%M'),
            'room': 'R101', 'topic': 'Normalization', 'method': 'MANUAL',
        }
        data.update(overrides)
        return data

    def make_session(self, assignment=None, status=AttendanceSession.Status.ONGOING,
                     conducted_by=None, date='2026-12-05', start='11:00'):
        return AttendanceSession.objects.create(
            class_assignment=assignment or self.assignment,
            conducted_by=conducted_by or self.faculty,
            date=date, start_time=start, status=status)

    # -- dashboard ---------------------------------------------------------------
    def test_dashboard_shows_identity_assignments_and_real_counts(self):
        response = self.client.get(reverse('dashboard:faculty_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'FAC001')
        self.assertContains(response, 'Meena')
        self.assertContains(response, 'CS301')
        self.assertContains(response, 'CSE')
        self.assertEqual(response.context['total_enrolled_students'], 2)
        self.assertEqual(response.context['session_count'], 1)
        self.assertEqual(response.context['assignment_count'], 2)
        self.assertEqual(response.context['recent_sessions'][0], self.old_session)

    # -- start / close --------------------------------------------------------------
    def test_start_session_success(self):
        response = self.client.post(reverse('faculty:session_start'), self.start_payload())
        session = AttendanceSession.objects.get(topic='Normalization')
        self.assertRedirects(
            response, reverse('faculty:session_detail', args=[session.pk]),
            fetch_redirect_response=False)
        self.assertEqual(session.class_assignment, self.assignment)
        self.assertEqual(session.conducted_by, self.faculty)
        self.assertEqual(session.status, AttendanceSession.Status.ONGOING)

    def test_start_session_unassigned_combination_rejected(self):
        response = self.client.post(reverse('faculty:session_start'), self.start_payload(
            subject=str(self.subject401.pk)))  # CS401 is not taught to section A (sem 3)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'not assigned to teach')
        self.assertFalse(AttendanceSession.objects.filter(topic='Normalization').exists())

    def test_second_ongoing_session_for_same_class_rejected(self):
        self.make_session(status=AttendanceSession.Status.ONGOING)
        response = self.client.post(reverse('faculty:session_start'), self.start_payload())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ongoing session already exists')

    def test_close_session_by_owner(self):
        start_dt = timezone.localtime() - timedelta(hours=1)
        session = self.make_session(
            date=start_dt.date().isoformat(), start=start_dt.strftime('%H:%M'))
        response = self.client.post(reverse('faculty:session_close', args=[session.pk]))
        self.assertRedirects(
            response, reverse('faculty:session_detail', args=[session.pk]),
            fetch_redirect_response=False)
        session.refresh_from_db()
        self.assertEqual(session.status, AttendanceSession.Status.COMPLETED)
        self.assertIsNotNone(session.end_time)
        self.assertGreater(session.end_time, session.start_time)

    def test_other_faculty_cannot_view_or_close_session(self):
        session = self.make_session()
        self.client.force_login(self.other_faculty_user)
        self.assertEqual(
            self.client.get(reverse('faculty:session_detail', args=[session.pk])).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('faculty:session_close', args=[session.pk])).status_code, 403)
        session.refresh_from_db()
        self.assertEqual(session.status, AttendanceSession.Status.ONGOING)

    # -- session detail ------------------------------------------------------------------
    def test_session_detail_shows_present_absent_roster(self):
        response = self.client.get(
            reverse('faculty:session_detail', args=[self.old_session.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '1NT24CS001')
        self.assertContains(response, '1NT24CS002')
        self.assertEqual(response.context['counts']['PRESENT'], 1)
        self.assertEqual(response.context['counts']['ABSENT'], 1)
        self.assertEqual(response.context['counts']['enrolled'], 2)

    # -- reports ----------------------------------------------------------------------------
    def test_reports_filter_by_subject_and_date(self):
        newer = AttendanceSession.objects.create(
            class_assignment=self.assignment401, conducted_by=self.faculty,
            date='2026-12-05', start_time='12:00',
            status=AttendanceSession.Status.COMPLETED)
        for student in self.students:
            AttendanceRecord.objects.create(
                session=newer, student=student, status=AttendanceRecord.Status.PRESENT)

        response = self.client.get(
            reverse('faculty:reports'), {'subject': str(self.subject401.pk)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s.pk for s in response.context['page_obj']], [newer.pk])
        summary = {r['class_assignment__subject__code']: r
                   for r in response.context['by_assignment']}
        self.assertEqual(summary['CS401']['present_count'], 2)
        self.assertEqual(summary['CS401']['attendance_percentage'], 100.0)

        response = self.client.get(
            reverse('faculty:reports'), {'date_from': '2026-12-03', 'date_to': '2026-12-04'})
        self.assertEqual(response.context['total_sessions'], 0)

    # -- permissions ----------------------------------------------------------------------------
    def test_session_endpoints_permissions(self):
        session = self.make_session()
        urls = [
            reverse('faculty:session_start'),
            reverse('faculty:session_detail', args=[session.pk]),
            reverse('faculty:session_close', args=[session.pk]),
            reverse('faculty:reports'),
        ]
        self.client.force_login(self.student_user)
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        response = self.client.post(reverse('faculty:session_start'), self.start_payload())
        self.assertEqual(response.status_code, 403)

        self.client.logout()
        response = self.client.get(urls[1])
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:faculty_login'), response.url)

    def test_admin_can_view_but_not_start_session(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse('faculty:session_detail', args=[self.old_session.pk]))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(reverse('faculty:session_start'), self.start_payload())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AttendanceSession.objects.filter(topic='Normalization').exists())


class FacultyDashboardCompletionTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.dept = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.dept, name='Computer Science', code='CSE')
        self.sem3 = Semester.objects.create(semester_number=3, academic_year='2026-27')
        self.section = Section.objects.create(
            branch=self.branch, semester=self.sem3, name='A')
        self.other_section = Section.objects.create(
            branch=self.branch, semester=self.sem3, name='B')
        self.sub301 = Subject.objects.create(
            code='CS301', name='Database Systems', department=self.dept, semester_number=3)
        self.sub302 = Subject.objects.create(
            code='CS302', name='Algorithms', department=self.dept, semester_number=3)

        def make(username, role, first=''):
            return self.User.objects.create_user(
                username=username, password=PASSWORD, role=role,
                first_name=first, email=f'{username}@example.com')

        self.faculty_user = make('faculty1', self.User.Role.FACULTY, 'Meena')
        self.other_faculty_user = make('faculty2', self.User.Role.FACULTY, 'Omar')
        self.student_user = make('student1', self.User.Role.STUDENT, 'Asha')
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user, faculty_id='FAC001', department=self.dept)
        self.other_faculty = FacultyProfile.objects.create(
            user=self.other_faculty_user, faculty_id='FAC002', department=self.dept)
        self.assignment301 = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.sub301, section=self.section)
        self.assignment302 = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.sub302, section=self.section)
        self.other_assignment = ClassAssignment.objects.create(
            faculty=self.other_faculty, subject=self.sub301, section=self.other_section)
        self.student = StudentProfile.objects.create(
            user=self.student_user, usn='1NT24CS001', department=self.dept,
            branch=self.branch)
        StudentEnrollment.objects.create(
            student=self.student, section=self.section, semester=self.sem3)
        self.other_student = StudentProfile.objects.create(
            user=make('student9', self.User.Role.STUDENT, 'Zed'),
            usn='1NT24CS099', department=self.dept, branch=self.branch)
        StudentEnrollment.objects.create(
            student=self.other_student, section=self.other_section, semester=self.sem3)

        completed = AttendanceSession.Status.COMPLETED
        self._session(self.assignment301, 1, completed, AttendanceRecord.Status.PRESENT, self.student)
        self._session(self.assignment301, 2, completed, AttendanceRecord.Status.ABSENT, self.student, '10:00')
        self._session(self.assignment302, 1, completed, AttendanceRecord.Status.PRESENT, self.student)
        self._session(self.assignment301, 3, AttendanceSession.Status.ONGOING,
                      AttendanceRecord.Status.PRESENT, self.student, '11:00')
        self._session(self.other_assignment, 1, completed,
                      AttendanceRecord.Status.PRESENT, self.other_student)
        self.client.force_login(self.faculty_user)

    def _session(self, assignment, day, status, record_status, student, start='09:00'):
        session = AttendanceSession.objects.create(
            class_assignment=assignment,
            conducted_by=assignment.faculty,
            date=f'2026-12-{day:02d}', start_time=start, status=status)
        AttendanceRecord.objects.create(
            session=session, student=student, status=record_status)
        return session

    def test_dashboard_subject_stats_and_enrolled_preview(self):
        response = self.client.get(reverse('dashboard:faculty_dashboard'))
        self.assertEqual(response.status_code, 200)
        stats = {s['subject'].code: s for s in response.context['subject_stats']}
        self.assertEqual(
            (stats['CS301']['conducted'], stats['CS301']['attended'],
             stats['CS301']['absences'], stats['CS301']['percentage']),
            (2, 1, 1, 50.0))  # ongoing session excluded from finalized stats
        self.assertEqual(stats['CS302']['percentage'], 100.0)
        preview_usns = [e.student.usn for e in response.context['enrolled_preview']]
        self.assertIn('1NT24CS001', preview_usns)
        self.assertNotIn('1NT24CS099', preview_usns)  # other faculty's section

    def test_enrolled_students_page_own_only_and_search(self):
        response = self.client.get(reverse('faculty:enrolled_students'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '1NT24CS001')
        self.assertNotContains(response, '1NT24CS099')

        response = self.client.get(
            reverse('faculty:enrolled_students'), {'q': '1NT24CS001'})
        self.assertEqual(len(response.context['page_obj']), 1)

        response = self.client.get(
            reverse('faculty:enrolled_students'), {'subject': str(self.sub302.pk)})
        self.assertEqual(len(response.context['page_obj']), 1)

        self.client.force_login(self.student_user)
        self.assertEqual(
            self.client.get(reverse('faculty:enrolled_students')).status_code, 403)

    def test_csv_export_own_records_with_filters(self):
        response = self.client.get(reverse('faculty:export_csv'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv')
        body = response.content.decode()
        self.assertIn('USN,Student Name,Status', body)
        self.assertIn('1NT24CS001', body)
        self.assertNotIn('1NT24CS099', body)  # other faculty's student excluded
        self.assertNotIn('12.97', body)      # no coordinates in exports

        response = self.client.get(
            reverse('faculty:export_csv'), {'subject': str(self.sub302.pk)})
        body = response.content.decode()
        self.assertIn('CS302', body)
        self.assertNotIn('CS301', body)

        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(reverse('faculty:export_csv')).status_code, 403)


class HODDashboardCompletionTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.cse = Department.objects.create(name='Computer Science', code='CSE')
        self.ece = Department.objects.create(
            name='Electronics & Communication', code='ECE')
        self.branch_a = Branch.objects.create(
            department=self.cse, name='Computer Science', code='CSE-A')
        self.branch_b = Branch.objects.create(
            department=self.cse, name='Data Science', code='CSE-B')
        self.ece_branch = Branch.objects.create(
            department=self.ece, name='Electronics', code='ECE')
        self.sem3 = Semester.objects.create(semester_number=3, academic_year='2026-27')
        self.sem4 = Semester.objects.create(semester_number=4, academic_year='2026-27')
        self.section_a = Section.objects.create(
            branch=self.branch_a, semester=self.sem3, name='A')
        self.section_b = Section.objects.create(
            branch=self.branch_b, semester=self.sem4, name='A')
        self.ece_section = Section.objects.create(
            branch=self.ece_branch, semester=self.sem3, name='A')
        self.sub301 = Subject.objects.create(
            code='CS301', name='Database Systems', department=self.cse, semester_number=3)
        self.sub302 = Subject.objects.create(
            code='CS302', name='Machine Learning', department=self.cse, semester_number=4)
        self.sub_ec = Subject.objects.create(
            code='EC301', name='Circuits', department=self.ece, semester_number=3)

        def make(username, role, first=''):
            return self.User.objects.create_user(
                username=username, password=PASSWORD, role=role,
                first_name=first, email=f'{username}@example.com')

        self.faculty_user = make('faculty1', self.User.Role.FACULTY, 'Meena')
        self.ece_faculty_user = make('faculty9', self.User.Role.FACULTY, 'EceTeacher')
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user, faculty_id='FAC001', department=self.cse)
        self.ece_faculty = FacultyProfile.objects.create(
            user=self.ece_faculty_user, faculty_id='FAC009', department=self.ece)
        self.hod_user = make('hod1', self.User.Role.HOD, 'HODCSE')
        self.ece_hod_user = make('hod9', self.User.Role.HOD, 'HODECE')
        HODProfile.objects.create(user=self.hod_user, department=self.cse)
        HODProfile.objects.create(user=self.ece_hod_user, department=self.ece)
        self.assign301 = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.sub301, section=self.section_a)
        self.assign302 = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.sub302, section=self.section_b)
        self.assign_ec = ClassAssignment.objects.create(
            faculty=self.ece_faculty, subject=self.sub_ec, section=self.ece_section)

        def make_student(username, usn, dept, branch, section, semester):
            user = make(username, self.User.Role.STUDENT, username)
            profile = StudentProfile.objects.create(
                user=user, usn=usn, department=dept, branch=branch)
            StudentEnrollment.objects.create(
                student=profile, section=section, semester=semester)
            return profile

        self.low = make_student('lowstu', '1NT24CS001', self.cse, self.branch_a,
                                self.section_a, self.sem3)
        self.high = make_student('highstu', '1NT24CS002', self.cse, self.branch_a,
                                 self.section_a, self.sem3)
        self.ece_student = make_student('ecestu', '1NT24EC001', self.ece, self.ece_branch,
                                        self.ece_section, self.sem3)

        completed = AttendanceSession.Status.COMPLETED
        # CS301 (sem3, branch A): 4 sessions; low present x1/absent x3, high present x4.
        self.sessions301 = []
        for day in (1, 2, 3, 4):
            session = AttendanceSession.objects.create(
                class_assignment=self.assign301, conducted_by=self.faculty,
                date=f'2026-12-{day:02d}', start_time='09:00', status=completed)
            AttendanceRecord.objects.create(
                session=session, student=self.low,
                status=(AttendanceRecord.Status.PRESENT if day == 1
                        else AttendanceRecord.Status.ABSENT))
            AttendanceRecord.objects.create(
                session=session, student=self.high,
                status=AttendanceRecord.Status.PRESENT)
            self.sessions301.append(session)
        # CS302 (sem4, branch B): 2 completed sessions, no records needed.
        for day in (1, 2):
            AttendanceSession.objects.create(
                class_assignment=self.assign302, conducted_by=self.faculty,
                date=f'2026-12-{day:02d}', start_time='10:00', status=completed)
        # ECE session (other department) — must never leak into CSE HOD view.
        AttendanceSession.objects.create(
            class_assignment=self.assign_ec, conducted_by=self.ece_faculty,
            date='2026-12-01', start_time='11:00', status=completed)
        self.client.force_login(self.hod_user)

    def test_hod_dashboard_scoped_analytics(self):
        response = self.client.get(reverse('dashboard:hod_dashboard'))
        self.assertEqual(response.status_code, 200)
        ctx = response.context
        self.assertEqual(ctx['department'], self.cse)
        self.assertEqual(ctx['finalized_conducted'], 6)  # CSE only, ECE excluded

        branches = {b['label']: b for b in ctx['branch_stats']}
        self.assertEqual(branches['CSE-A (CSE)']['conducted'], 4)
        self.assertEqual(branches['CSE-A (CSE)']['attended'], 5)
        self.assertEqual(branches['CSE-A (CSE)']['percentage'], 62.5)
        semesters = {s['label']: s for s in ctx['semester_stats']}
        self.assertEqual(semesters['Semester 3 (2026-27)']['percentage'], 62.5)
        subjects = {s['subject'].code: s for s in ctx['subject_stats']}
        self.assertEqual(subjects['CS301']['percentage'], 62.5)
        self.assertEqual(subjects['CS302']['conducted'], 2)

        below_usns = [row['student'].usn for row in ctx['below_threshold']]
        self.assertIn('1NT24CS001', below_usns)        # low student 25%
        self.assertNotIn('1NT24CS002', below_usns)     # high student 100%
        self.assertNotIn('1NT24EC001', below_usns)     # other department

        faculty_stats = {f.faculty_id: f for f in ctx['faculty_stats']}
        self.assertIn('FAC001', faculty_stats)
        self.assertNotIn('FAC009', faculty_stats)
        self.assertEqual(faculty_stats['FAC001'].finalized_count, 6)

        self.assertContains(response, 'Branch-wise Attendance')
        self.assertContains(response, 'hodChartData')

    def _request_correction(self, record):
        self.client.force_login(self.low.user)
        response = self.client.post(
            reverse('attendance:correction_request', args=[record.pk]), {
                'requested_status': 'PRESENT',
                'reason': 'I was present but the QR scan failed because my phone battery died.',
            })
        self.assertRedirects(response, reverse('dashboard:student_dashboard'),
                             fetch_redirect_response=False)
        correction = AttendanceCorrectionRequest.objects.get(record=record)
        self.client.force_login(self.hod_user)
        return correction

    def test_correction_approve_flow_and_permissions(self):
        absent_record = AttendanceRecord.objects.get(
            session=self.sessions301[1], student=self.low)
        correction = self._request_correction(absent_record)
        self.assertEqual(correction.status, 'PENDING')

        # Duplicate pending request is rejected.
        self.client.force_login(self.low.user)
        response = self.client.post(
            reverse('attendance:correction_request', args=[absent_record.pk]), {
                'requested_status': 'PRESENT',
                'reason': 'Duplicate request attempt with enough explanation text.',
            })
        self.assertContains(response, 'already pending')
        self.assertEqual(AttendanceCorrectionRequest.objects.filter(
            record=absent_record).count(), 1)

        # Other-department HOD cannot approve.
        self.client.force_login(self.ece_hod_user)
        response = self.client.post(
            reverse('faculty:hod_correction_approve', args=[correction.pk]), {})
        self.assertEqual(response.status_code, 403)
        absent_record.refresh_from_db()
        self.assertEqual(absent_record.status, AttendanceRecord.Status.ABSENT)

        # Own-department HOD approves -> record updated atomically.
        self.client.force_login(self.hod_user)
        response = self.client.post(
            reverse('faculty:hod_correction_approve', args=[correction.pk]),
            {'review_note': 'Verified with faculty.'})
        self.assertRedirects(response, reverse('faculty:hod_corrections'),
                             fetch_redirect_response=False)
        correction.refresh_from_db()
        absent_record.refresh_from_db()
        self.assertEqual(correction.status, 'APPROVED')
        self.assertEqual(correction.reviewed_by, self.hod_user)
        self.assertEqual(absent_record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(absent_record.marked_by, self.hod_user)

    def test_correction_reject_flow(self):
        absent_record = AttendanceRecord.objects.get(
            session=self.sessions301[2], student=self.low)
        correction = self._request_correction(absent_record)
        response = self.client.post(
            reverse('faculty:hod_correction_reject', args=[correction.pk]),
            {'review_note': 'No evidence provided.'})
        self.assertRedirects(response, reverse('faculty:hod_corrections'),
                             fetch_redirect_response=False)
        correction.refresh_from_db()
        absent_record.refresh_from_db()
        self.assertEqual(correction.status, 'REJECTED')
        self.assertEqual(absent_record.status, AttendanceRecord.Status.ABSENT)

    def test_correction_permissions_for_other_roles(self):
        absent_record = AttendanceRecord.objects.get(
            session=self.sessions301[3], student=self.low)
        # Faculty cannot open the HOD correction queue.
        self.client.force_login(self.faculty_user)
        self.assertEqual(
            self.client.get(reverse('faculty:hod_corrections')).status_code, 403)
        # A student cannot request correction of someone else's record.
        self.client.force_login(self.high.user)
        self.assertEqual(self.client.get(
            reverse('attendance:correction_request', args=[absent_record.pk])
        ).status_code, 404)
