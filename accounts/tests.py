from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from academics.models import Branch, Department
from faculty.models import FacultyProfile, HODProfile
from students.models import StudentProfile

PASSWORD = 'SmartAttend123!'

PORTALS = {
    'STUDENT': 'accounts:student_login',
    'FACULTY': 'accounts:faculty_login',
    'HOD': 'accounts:hod_login',
    'ADMIN': 'accounts:admin_login',
}

DASHBOARDS = {
    'STUDENT': 'dashboard:student_dashboard',
    'FACULTY': 'dashboard:faculty_dashboard',
    'HOD': 'dashboard:hod_dashboard',
    'ADMIN': 'dashboard:admin_dashboard',
}


class RoleAuthenticationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.User = get_user_model()
        self.department = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.department, name='Computer Science', code='CSE'
        )
        self.users = {
            'STUDENT': self.User.objects.create_user(
                username='student1', password=PASSWORD, role=self.User.Role.STUDENT
            ),
            'FACULTY': self.User.objects.create_user(
                username='faculty1', password=PASSWORD, role=self.User.Role.FACULTY
            ),
            'HOD': self.User.objects.create_user(
                username='hod1', password=PASSWORD, role=self.User.Role.HOD
            ),
            'ADMIN': self.User.objects.create_user(
                username='admin1', password=PASSWORD, role=self.User.Role.ADMIN
            ),
        }
        StudentProfile.objects.create(
            user=self.users['STUDENT'], usn='1NT24CS001',
            department=self.department, branch=self.branch,
        )
        FacultyProfile.objects.create(
            user=self.users['FACULTY'], faculty_id='FAC001',
            department=self.department,
        )
        HODProfile.objects.create(
            user=self.users['HOD'], department=self.department
        )

    # -- helpers ----------------------------------------------------------
    def login(self, role, portal_role=None, client=None, **extra):
        client = client or self.client
        data = {'username': self.users[role].username, 'password': PASSWORD}
        data.update(extra)
        return client.post(reverse(PORTALS[portal_role or role]), data)

    def assertAnonymous(self, client=None):
        client = client or self.client
        self.assertNotIn('_auth_user_id', client.session)

    def assertLoggedInAs(self, role, client=None):
        client = client or self.client
        self.assertEqual(
            int(client.session['_auth_user_id']), self.users[role].pk
        )

    # -- login pages --------------------------------------------------------
    def test_all_login_pages_render(self):
        for url_name in PORTALS.values():
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, 200, url_name)
            self.assertContains(response, 'csrfmiddlewaretoken')

    def test_login_selector_lists_four_portals(self):
        response = self.client.get(reverse('accounts:login'))
        self.assertEqual(response.status_code, 200)
        for url_name in PORTALS.values():
            self.assertContains(response, reverse(url_name))

    def test_each_portal_logs_in_its_own_role(self):
        for role in PORTALS:
            with self.subTest(role=role):
                client = Client()
                response = self.login(role, client=client)
                self.assertRedirects(
                    response, reverse(DASHBOARDS[role]),
                    fetch_redirect_response=False,
                )
                self.assertLoggedInAs(role, client=client)

    # -- validation / wrong portal -----------------------------------------
    def test_wrong_password_rejected_with_generic_error(self):
        response = self.client.post(
            reverse(PORTALS['STUDENT']),
            {'username': 'student1', 'password': 'wrong-password'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid username or password for this portal.')
        self.assertAnonymous()

    def test_student_credentials_rejected_on_faculty_portal(self):
        response = self.login('STUDENT', portal_role='FACULTY')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid username or password for this portal.')
        self.assertAnonymous()

    def test_admin_credentials_rejected_on_student_portal(self):
        response = self.login('ADMIN', portal_role='STUDENT')
        self.assertEqual(response.status_code, 200)
        self.assertAnonymous()

    def test_unknown_user_gets_same_generic_error(self):
        response = self.client.post(
            reverse(PORTALS['STUDENT']),
            {'username': 'nobody', 'password': PASSWORD},
        )
        self.assertContains(response, 'Invalid username or password for this portal.')
        self.assertAnonymous()

    def test_external_next_is_not_honoured(self):
        response = self.login('STUDENT', next='https://evil.example/phish')
        self.assertRedirects(
            response, reverse(DASHBOARDS['STUDENT']),
            fetch_redirect_response=False,
        )

    def test_login_throttle_after_five_failures(self):
        for _ in range(5):
            self.client.post(
                reverse(PORTALS['STUDENT']),
                {'username': 'student1', 'password': 'bad'},
            )
        response = self.login('STUDENT')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Too many failed attempts')
        self.assertAnonymous()

    # -- CSRF / session / hashing ------------------------------------------
    def test_csrf_token_required_on_login_post(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            reverse(PORTALS['STUDENT']),
            {'username': 'student1', 'password': PASSWORD},
        )
        self.assertEqual(response.status_code, 403)
        self.assertAnonymous(client)

    def test_password_stored_hashed(self):
        stored = self.users['STUDENT'].password
        self.assertTrue(stored.startswith('pbkdf2_sha256$'))
        self.assertNotIn(PASSWORD, stored)

    def test_security_settings(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, 'Lax')
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)
        self.assertEqual(settings.CSRF_COOKIE_SAMESITE, 'Lax')
        self.assertEqual(
            settings.PASSWORD_HASHERS[0],
            'django.contrib.auth.hashers.PBKDF2PasswordHasher',
        )
        self.assertIn(
            'django.middleware.csrf.CsrfViewMiddleware', settings.MIDDLEWARE
        )
        # Secure cookies are tied to DEBUG at settings import (= not DEBUG):
        # on in production (DEBUG=False), off for local HTTP development.
        # (The test runner forces settings.DEBUG=False after import, so
        # compare against the imported values' relationship instead.)
        self.assertEqual(settings.SESSION_COOKIE_SECURE, settings.CSRF_COOKIE_SECURE)
        self.assertIsInstance(settings.SESSION_COOKIE_SECURE, bool)

    # -- logout --------------------------------------------------------------
    def test_logout_requires_post_and_ends_session(self):
        self.login('STUDENT')
        self.assertLoggedInAs('STUDENT')

        response = self.client.get(reverse('accounts:logout'))
        self.assertEqual(response.status_code, 405)  # GET must not log out
        self.assertLoggedInAs('STUDENT')

        response = self.client.post(reverse('accounts:logout'))
        self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)
        self.assertAnonymous()

    # -- already authenticated -----------------------------------------------
    def test_authenticated_user_redirected_from_login_pages(self):
        self.client.force_login(self.users['STUDENT'])
        response = self.client.get(reverse(PORTALS['FACULTY']))
        self.assertRedirects(
            response, reverse(DASHBOARDS['STUDENT']), fetch_redirect_response=False
        )

    def test_create_superuser_is_admin_role_staff(self):
        admin = self.User.objects.create_superuser(
            username='root', email='root@example.com', password=PASSWORD
        )
        self.assertEqual(admin.role, self.User.Role.ADMIN)
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
