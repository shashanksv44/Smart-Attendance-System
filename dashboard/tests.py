from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from academics.models import Branch, Department
from faculty.models import FacultyProfile, HODProfile
from students.models import StudentProfile

DASHBOARDS = {
    'STUDENT': 'dashboard:student_dashboard',
    'FACULTY': 'dashboard:faculty_dashboard',
    'HOD': 'dashboard:hod_dashboard',
    'ADMIN': 'dashboard:admin_dashboard',
}
LOGINS = {
    'STUDENT': 'accounts:student_login',
    'FACULTY': 'accounts:faculty_login',
    'HOD': 'accounts:hod_login',
    'ADMIN': 'accounts:admin_login',
}
PASSWORD = 'SmartAttend123!'


class DashboardAccessControlTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.cse = Department.objects.create(name='Computer Science', code='CSE')
        self.ece = Department.objects.create(
            name='Electronics & Communication', code='ECE'
        )
        self.cse_branch = Branch.objects.create(
            department=self.cse, name='Computer Science', code='CSE'
        )
        self.ece_branch = Branch.objects.create(
            department=self.ece, name='Electronics', code='ECE'
        )

        def make_user(username, role):
            return self.User.objects.create_user(
                username=username, password=PASSWORD, role=role
            )

        self.users = {
            'STUDENT': make_user('student1', self.User.Role.STUDENT),
            'FACULTY': make_user('faculty1', self.User.Role.FACULTY),
            'HOD': make_user('hod1', self.User.Role.HOD),
            'ADMIN': make_user('admin1', self.User.Role.ADMIN),
        }
        # CSE people (the HOD's department)
        StudentProfile.objects.create(
            user=self.users['STUDENT'], usn='1NT24CS001',
            department=self.cse, branch=self.cse_branch,
        )
        FacultyProfile.objects.create(
            user=self.users['FACULTY'], faculty_id='FAC001', department=self.cse
        )
        HODProfile.objects.create(user=self.users['HOD'], department=self.cse)
        # ECE people — must be invisible to the CSE HOD
        ece_student = make_user('student2', self.User.Role.STUDENT)
        StudentProfile.objects.create(
            user=ece_student, usn='1NT24EC001',
            department=self.ece, branch=self.ece_branch,
        )
        ece_faculty = make_user('faculty2', self.User.Role.FACULTY)
        FacultyProfile.objects.create(
            user=ece_faculty, faculty_id='FAC002', department=self.ece
        )

    def dashboard(self, role):
        return reverse(DASHBOARDS[role])

    # -- each role lands on its own dashboard --------------------------------
    def test_each_role_sees_its_dashboard(self):
        for role in DASHBOARDS:
            with self.subTest(role=role):
                self.client.force_login(self.users[role])
                response = self.client.get(self.dashboard(role))
                self.assertEqual(response.status_code, 200)
                self.client.logout()

    def test_dashboard_home_dispatches_by_role(self):
        for role, url_name in DASHBOARDS.items():
            with self.subTest(role=role):
                self.client.force_login(self.users[role])
                response = self.client.get(reverse('dashboard:home'))
                self.assertRedirects(
                    response, reverse(url_name), fetch_redirect_response=False
                )
                self.client.logout()

    # -- unauthorized access ---------------------------------------------------
    def test_anonymous_redirected_to_that_roles_login(self):
        for role in DASHBOARDS:
            with self.subTest(role=role):
                response = self.client.get(self.dashboard(role))
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse(LOGINS[role]), response.url)

    def test_anonymous_dashboard_home_goes_to_login_selector(self):
        response = self.client.get(reverse('dashboard:home'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:login'), response.url)

    def test_student_blocked_from_faculty_hod_admin(self):
        self.client.force_login(self.users['STUDENT'])
        for role in ('FACULTY', 'HOD', 'ADMIN'):
            with self.subTest(target=role):
                self.assertEqual(self.client.get(self.dashboard(role)).status_code, 403)

    def test_faculty_blocked_from_student_hod_admin(self):
        self.client.force_login(self.users['FACULTY'])
        for role in ('STUDENT', 'HOD', 'ADMIN'):
            with self.subTest(target=role):
                self.assertEqual(self.client.get(self.dashboard(role)).status_code, 403)

    def test_hod_blocked_from_student_faculty_admin(self):
        self.client.force_login(self.users['HOD'])
        for role in ('STUDENT', 'FACULTY', 'ADMIN'):
            with self.subTest(target=role):
                self.assertEqual(self.client.get(self.dashboard(role)).status_code, 403)

    def test_admin_has_complete_access(self):
        self.client.force_login(self.users['ADMIN'])
        for role in DASHBOARDS.values():
            with self.subTest(target=role):
                self.assertEqual(self.client.get(reverse(role)).status_code, 200)

    # -- HOD department isolation ------------------------------------------------
    def test_hod_dashboard_scoped_to_own_department(self):
        self.client.force_login(self.users['HOD'])
        response = self.client.get(self.dashboard('HOD'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['department'], self.cse)
        self.assertEqual(response.context['student_count'], 1)   # not the ECE student
        self.assertEqual(response.context['faculty_count'], 1)   # not the ECE faculty
        self.assertEqual(response.context['branch_count'], 1)


class AdminDashboardCompletionTests(TestCase):
    def setUp(self):
        from academics.models import Semester, Subject
        from attendance.models import AttendanceRecord, AttendanceSession
        from faculty.models import FacultyProfile, HODProfile
        from students.models import StudentProfile

        self.User = get_user_model()
        self.dept = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.dept, name='Computer Science', code='CSE')
        self.semester = Semester.objects.create(semester_number=3, academic_year='2026-27')
        self.subject = Subject.objects.create(
            code='CS301', name='Database Systems', department=self.dept, semester_number=3)
        self.admin = self.User.objects.create_user(
            username='admin1', password=PASSWORD, role=self.User.Role.ADMIN)
        self.student_user = self.User.objects.create_user(
            username='student1', password=PASSWORD, role=self.User.Role.STUDENT)
        self.profile = StudentProfile.objects.create(
            user=self.student_user, usn='1NT24CS001', department=self.dept,
            branch=self.branch)
        faculty_user = self.User.objects.create_user(
            username='faculty1', password=PASSWORD, role=self.User.Role.FACULTY)
        self.faculty = FacultyProfile.objects.create(
            user=faculty_user, faculty_id='FAC001', department=self.dept)
        hod_user = self.User.objects.create_user(
            username='hod1', password=PASSWORD, role=self.User.Role.HOD)
        HODProfile.objects.create(user=hod_user, department=self.dept)
        self.client.force_login(self.admin)
        self._AttendanceSession = AttendanceSession
        self._AttendanceRecord = AttendanceRecord

    def test_admin_dashboard_totals_and_overall_attendance(self):
        from academics.models import ClassAssignment, Section

        section = Section.objects.create(
            branch=self.branch, semester=self.semester, name='A')
        assignment = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject, section=section)
        session = self._AttendanceSession.objects.create(
            class_assignment=assignment, conducted_by=self.faculty,
            date='2026-12-01', start_time='09:00',
            status=self._AttendanceSession.Status.COMPLETED)
        other = StudentProfile.objects.create(
            user=self.User.objects.create_user(
                username='student2', password=PASSWORD, role=self.User.Role.STUDENT),
            usn='1NT24CS002', department=self.dept, branch=self.branch)
        self._AttendanceRecord.objects.create(
            session=session, student=self.profile,
            status=self._AttendanceRecord.Status.PRESENT)
        self._AttendanceRecord.objects.create(
            session=session, student=other,
            status=self._AttendanceRecord.Status.ABSENT)

        response = self.client.get(reverse('dashboard:admin_dashboard'))
        self.assertEqual(response.status_code, 200)
        ctx = response.context
        self.assertEqual(ctx['student_count'], 2)
        self.assertEqual(ctx['faculty_count'], 1)
        self.assertEqual(ctx['hod_count'], 1)
        self.assertEqual(ctx['department_count'], 1)
        self.assertEqual(ctx['subject_count'], 1)
        self.assertEqual(ctx['overall_percentage'], 50.0)
        self.assertContains(response, 'Total students')
        self.assertContains(response, 'attendanceStatusChart')

    def test_admin_users_search_and_toggle(self):
        response = self.client.get(
            reverse('dashboard:admin_users'), {'q': '1NT24CS001'})
        self.assertEqual([u.username for u in response.context['page_obj']], ['student1'])

        response = self.client.get(
            reverse('dashboard:admin_users'), {'role': 'FACULTY'})
        self.assertEqual(
            {u.role for u in response.context['page_obj']}, {'FACULTY'})

        # Self-deactivation is refused.
        self.client.post(
            reverse('dashboard:admin_user_toggle_active', args=[self.admin.pk]), {})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

        # Deactivating a student syncs user + profile.
        self.client.post(
            reverse('dashboard:admin_user_toggle_active', args=[self.student_user.pk]), {})
        self.student_user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertFalse(self.student_user.is_active)
        self.assertFalse(self.profile.is_active)

    def test_admin_users_permissions(self):
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(reverse('dashboard:admin_users')).status_code, 403)
        self.assertEqual(self.client.post(
            reverse('dashboard:admin_user_toggle_active', args=[self.admin.pk]), {}
        ).status_code, 403)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_shortage_threshold_uses_settings_default(self):
        self.client.force_login(self.student_user)
        response = self.client.get(reverse('dashboard:student_dashboard'))
        self.assertEqual(response.context['shortage_threshold'], 75.0)
        self.assertNotContains(response, 'verify_location')


class StudentDashboardAnalyticsTests(TestCase):
    def setUp(self):
        from academics.models import ClassAssignment, Section, Semester, Subject
        from attendance.models import AttendanceRecord, AttendanceSession
        from faculty.models import FacultyProfile
        from students.models import StudentEnrollment, StudentProfile

        self._models = (ClassAssignment, Section, Semester, Subject,
                        AttendanceRecord, AttendanceSession, StudentEnrollment)
        self.User = get_user_model()
        self.dept = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.dept, name='Computer Science', code='CSE')
        self.semester = Semester.objects.create(
            semester_number=3, academic_year='2026-27')
        self.section = Section.objects.create(
            branch=self.branch, semester=self.semester, name='A')
        self.other_section = Section.objects.create(
            branch=self.branch, semester=self.semester, name='B')
        self.subject_a = Subject.objects.create(
            code='CS301', name='Database Systems', department=self.dept,
            semester_number=3)
        self.subject_b = Subject.objects.create(
            code='CS302', name='Algorithms', department=self.dept, semester_number=3)

        faculty_user = self.User.objects.create_user(
            username='faculty1', password=PASSWORD, role=self.User.Role.FACULTY)
        self.faculty = FacultyProfile.objects.create(
            user=faculty_user, faculty_id='FAC001', department=self.dept)
        self.assignment_a = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject_a, section=self.section)
        self.assignment_b = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject_b, section=self.section)
        self.assignment_other = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject_a, section=self.other_section)

        self.student_user = self.User.objects.create_user(
            username='student1', password=PASSWORD,
            role=self.User.Role.STUDENT, first_name='Asha')
        self.profile = StudentProfile.objects.create(
            user=self.student_user, usn='1NT24CS001', department=self.dept,
            branch=self.branch, current_semester=self.semester)
        StudentEnrollment.objects.create(
            student=self.profile, section=self.section, semester=self.semester)
        self.client.force_login(self.student_user)

    def _session(self, assignment, day, status, record_status=None, start='09:00'):
        from academics.models import ClassAssignment  # noqa: F401
        from attendance.models import AttendanceRecord, AttendanceSession

        session = AttendanceSession.objects.create(
            class_assignment=assignment, conducted_by=self.faculty,
            date=f'2026-12-{day:02d}', start_time=start, status=status)
        if record_status:
            AttendanceRecord.objects.create(
                session=session, student=self.profile, status=record_status,
                marked_by=self.faculty_user if hasattr(self, 'faculty_user') else None)
        return session

    def _seed_attendance(self, AttendanceSession, AttendanceRecord):
        completed = AttendanceSession.Status.COMPLETED
        # Subject A: 4 finalized — Present, Late, Absent, Excused
        self._session(self.assignment_a, 1, completed, AttendanceRecord.Status.PRESENT)
        self._session(self.assignment_a, 2, completed, AttendanceRecord.Status.LATE, '10:00')
        self._session(self.assignment_a, 3, completed, AttendanceRecord.Status.ABSENT, '11:00')
        self._session(self.assignment_a, 4, completed, AttendanceRecord.Status.EXCUSED, '12:00')
        # Subject B: 2 finalized — both Present
        self._session(self.assignment_b, 1, completed, AttendanceRecord.Status.PRESENT)
        self._session(self.assignment_b, 2, completed, AttendanceRecord.Status.PRESENT, '10:00')
        # Ongoing (not finalized) Present must not affect the percentage.
        self._session(self.assignment_a, 5, AttendanceSession.Status.ONGOING,
                      AttendanceRecord.Status.PRESENT, '13:00')
        # Finalized session in a section the student is not enrolled in.
        self._session(self.assignment_other, 6, completed,
                      AttendanceRecord.Status.PRESENT, '14:00')

    def test_dashboard_percentages_subject_cards_and_absent_dates(self):
        from attendance.models import AttendanceRecord, AttendanceSession

        self._seed_attendance(AttendanceSession, AttendanceRecord)
        response = self.client.get(reverse('dashboard:student_dashboard'))
        self.assertEqual(response.status_code, 200)
        ctx = response.context
        # Finalized-only formula: attended (P+L) / conducted * 100.
        self.assertEqual(ctx['finalized_conducted'], 6)
        self.assertEqual(ctx['classes_attended'], 4)
        self.assertEqual(ctx['classes_missed'], 2)
        self.assertEqual(ctx['overall_percentage'], 66.7)
        self.assertTrue(ctx['overall_shortage'])

        stats = {s['subject'].code: s for s in ctx['subject_stats']}
        self.assertEqual(
            (stats['CS301']['conducted'], stats['CS301']['attended'],
             stats['CS301']['absences'], stats['CS301']['percentage']),
            (4, 2, 1, 50.0))
        self.assertTrue(stats['CS301']['shortage'])
        self.assertEqual(
            (stats['CS302']['conducted'], stats['CS302']['attended'],
             stats['CS302']['absences'], stats['CS302']['percentage']),
            (2, 2, 0, 100.0))
        self.assertFalse(stats['CS302']['shortage'])

        self.assertEqual(len(ctx['absent_records']), 1)
        self.assertEqual(str(ctx['absent_records'][0].session.date), '2026-12-03')

        self.assertContains(response, 'Database Systems')
        self.assertContains(response, '66.7%')
        self.assertContains(response, 'shortage warning')
        self.assertContains(response, 'studentChartData')
        self.assertContains(response, 'Absent Class Dates')
        self.assertContains(response, reverse('attendance:scanner'))

    def test_empty_dashboard_zero_division_safe(self):
        response = self.client.get(reverse('dashboard:student_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['finalized_conducted'], 0)
        self.assertEqual(response.context['overall_percentage'], 0.0)
        self.assertEqual(response.context['subject_stats'], [])

    def test_profile_management_update_and_protection(self):
        url = reverse('students:profile')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '1NT24CS001')  # read-only identity shown

        response = self.client.post(url, {
            'first_name': 'Asha', 'last_name': 'Rao',
            'email': 'asha.new@example.com', 'phone': '9876543210',
            'gender': 'FEMALE', 'date_of_birth': '2005-05-01',
            'address': 'Bengaluru', 'admission_year': '2024',
            'usn': 'HACKED123',
        })
        self.assertRedirects(response, reverse('dashboard:student_dashboard'),
                             fetch_redirect_response=False)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.user.get_full_name(), 'Asha Rao')
        self.assertEqual(self.profile.user.email, 'asha.new@example.com')
        self.assertEqual(self.profile.phone, '9876543210')
        self.assertEqual(self.profile.usn, '1NT24CS001')  # unchanged

    def test_profile_duplicate_email_rejected(self):
        self.User.objects.create_user(
            username='other1', password=PASSWORD, role=self.User.Role.STUDENT,
            email='other@example.com')
        response = self.client.post(reverse('students:profile'), {
            'first_name': 'Asha', 'last_name': '', 'email': 'OTHER@example.com',
            'phone': '', 'gender': '', 'date_of_birth': '', 'address': '',
            'admission_year': '',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'already exists')
        self.profile.refresh_from_db()
        self.assertNotEqual(self.profile.user.email, 'other@example.com')

    def test_profile_permissions(self):
        faculty = self.faculty.user
        self.client.force_login(faculty)
        self.assertEqual(self.client.get(reverse('students:profile')).status_code, 403)
        self.client.logout()
        response = self.client.get(reverse('students:profile'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:student_login'), response.url)
