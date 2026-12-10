from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from faculty.models import FacultyProfile

from .models import (
    Branch,
    ClassAssignment,
    Department,
    Section,
    Semester,
    Subject,
)

PASSWORD = 'SmartAttend123!'

LIST_URLS = [
    'academics:department_list', 'academics:branch_list', 'academics:semester_list',
    'academics:section_list', 'academics:subject_list', 'academics:assignment_list',
]


class AdminAcademicsManagementTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.admin = self.User.objects.create_user(
            username='admin1', password=PASSWORD, role=self.User.Role.ADMIN)
        self.student_user = self.User.objects.create_user(
            username='student1', password=PASSWORD, role=self.User.Role.STUDENT)
        self.faculty_user = self.User.objects.create_user(
            username='faculty1', password=PASSWORD, role=self.User.Role.FACULTY)
        self.hod_user = self.User.objects.create_user(
            username='hod1', password=PASSWORD, role=self.User.Role.HOD)
        self.cse = Department.objects.create(name='Computer Science', code='CSE')
        self.ece = Department.objects.create(
            name='Electronics & Communication', code='ECE')
        self.branch = Branch.objects.create(
            department=self.cse, name='Computer Science', code='CSE')
        self.semester = Semester.objects.create(
            semester_number=3, academic_year='2026-27')
        self.section = Section.objects.create(
            branch=self.branch, semester=self.semester, name='A')
        self.subject = Subject.objects.create(
            code='CS301', name='Database Systems', department=self.cse,
            semester_number=3)
        self.faculty = FacultyProfile.objects.create(
            user=self.faculty_user, faculty_id='FAC001', department=self.cse)
        self.client.force_login(self.admin)

    # -- CRUD ----------------------------------------------------------------------
    def test_department_create_edit_toggle(self):
        response = self.client.post(reverse('academics:department_create'), {
            'name': 'Mechanical Engineering', 'code': 'mec', 'description': '',
            'is_active': 'on'})
        self.assertRedirects(response, reverse('academics:department_list'))
        dept = Department.objects.get(code='MEC')  # code upper-cased
        response = self.client.post(
            reverse('academics:department_edit', args=[dept.pk]),
            {'name': 'Mechanical', 'code': 'MEC', 'description': 'Mech', 'is_active': 'on'})
        self.assertRedirects(response, reverse('academics:department_list'))
        dept.refresh_from_db()
        self.assertEqual(dept.name, 'Mechanical')
        self.client.post(reverse('academics:department_toggle_active', args=[dept.pk]))
        dept.refresh_from_db()
        self.assertFalse(dept.is_active)

    def test_branch_create(self):
        response = self.client.post(reverse('academics:branch_create'), {
            'department': str(self.ece.pk), 'name': 'Electronics',
            'code': 'ece', 'is_active': 'on'})
        self.assertRedirects(response, reverse('academics:branch_list'))
        self.assertTrue(Branch.objects.filter(code='ECE', department=self.ece).exists())

    def test_semester_create_and_year_validation(self):
        bad = self.client.post(reverse('academics:semester_create'), {
            'semester_number': '1', 'academic_year': '2026', 'is_active': 'on'})
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(Semester.objects.filter(semester_number=1).exists())

        good = self.client.post(reverse('academics:semester_create'), {
            'semester_number': '1', 'academic_year': '2026-27', 'is_active': 'on'})
        self.assertRedirects(good, reverse('academics:semester_list'))
        self.assertTrue(Semester.objects.filter(
            semester_number=1, academic_year='2026-27').exists())

    def test_section_create(self):
        response = self.client.post(reverse('academics:section_create'), {
            'branch': str(self.branch.pk), 'semester': str(self.semester.pk),
            'name': 'B', 'capacity': '60', 'is_active': 'on'})
        self.assertRedirects(response, reverse('academics:section_list'))
        self.assertTrue(Section.objects.filter(
            branch=self.branch, semester=self.semester, name='B').exists())

    def test_subject_create_edit_toggle(self):
        response = self.client.post(reverse('academics:subject_create'), {
            'code': 'cs302', 'name': 'Algorithms', 'department': str(self.cse.pk),
            'semester_number': '3', 'credits': '4', 'is_active': 'on'})
        self.assertRedirects(response, reverse('academics:subject_list'))
        subject = Subject.objects.get(code='CS302')
        self.client.post(reverse('academics:subject_edit', args=[subject.pk]), {
            'code': 'CS302', 'name': 'Algorithms & Data Structures',
            'department': str(self.cse.pk), 'semester_number': '4',
            'credits': '4', 'is_active': 'on'})
        subject.refresh_from_db()
        self.assertEqual(subject.name, 'Algorithms & Data Structures')
        self.client.post(reverse('academics:subject_toggle_active', args=[subject.pk]))
        subject.refresh_from_db()
        self.assertFalse(subject.is_active)

    def test_assign_subject_to_faculty(self):
        response = self.client.post(reverse('academics:assignment_create'), {
            'faculty': str(self.faculty.pk), 'subject': str(self.subject.pk),
            'section': str(self.section.pk), 'is_active': 'on'})
        self.assertRedirects(response, reverse('academics:assignment_list'))
        self.assertTrue(ClassAssignment.objects.filter(
            faculty=self.faculty, subject=self.subject, section=self.section).exists())

    def test_assignment_mismatch_rejected(self):
        wrong_sem_subject = Subject.objects.create(
            code='CS401', name='Advanced DB', department=self.cse, semester_number=4)
        response = self.client.post(reverse('academics:assignment_create'), {
            'faculty': str(self.faculty.pk), 'subject': str(wrong_sem_subject.pk),
            'section': str(self.section.pk), 'is_active': 'on'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Subject semester must match')
        self.assertFalse(ClassAssignment.objects.exists())

    # -- search / filter / sort --------------------------------------------------------
    def test_department_and_subject_list_queries(self):
        Subject.objects.create(code='EC201', name='Circuits',
                               department=self.ece, semester_number=3)
        response = self.client.get(reverse('academics:subject_list'), {'q': 'Circuits'})
        self.assertEqual([s.code for s in response.context['page_obj']], ['EC201'])

        response = self.client.get(
            reverse('academics:subject_list'), {'department': str(self.cse.pk)})
        self.assertEqual([s.code for s in response.context['page_obj']], ['CS301'])

        response = self.client.get(
            reverse('academics:department_list'), {'sort': 'code', 'dir': 'desc'})
        codes = [d.code for d in response.context['page_obj']]
        self.assertEqual(codes, sorted(codes, reverse=True))

    # -- permissions -----------------------------------------------------------------------
    def test_only_admin_can_manage_academics(self):
        for user in (self.student_user, self.faculty_user, self.hod_user):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                for url_name in LIST_URLS:
                    self.assertEqual(
                        self.client.get(reverse(url_name)).status_code, 403, url_name)
                response = self.client.post(reverse('academics:subject_create'), {
                    'code': 'HACK1', 'name': 'Nope', 'department': str(self.cse.pk),
                    'semester_number': '3', 'credits': '3', 'is_active': 'on'})
                self.assertEqual(response.status_code, 403)
                self.assertFalse(Subject.objects.filter(code='HACK1').exists())
                self.client.logout()

    def test_anonymous_redirected_to_admin_login(self):
        self.client.logout()
        response = self.client.get(reverse('academics:department_list'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:admin_login'), response.url)
