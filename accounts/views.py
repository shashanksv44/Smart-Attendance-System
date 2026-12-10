"""Role-based authentication views.

Security properties:
- Passwords are verified by Django's ModelBackend (PBKDF2 hashes).
- A portal only logs in users whose role matches that portal.
- Wrong-portal/wrong-password failures return one generic message and
  feed a cache-based throttle (5 failures / 15 min per portal+IP+user).
- ``django_login`` rotates the session key; logout requires POST + CSRF.
- Post-login ``next`` is accepted only if it is a safe local URL under
  that role's own dashboard (no open redirects).
"""

from django.contrib.auth import get_user_model, login as django_login
from django.contrib.auth.views import LogoutView
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import FormView

from core.models import AuditLog

from .decorators import dashboard_url_for_role
from .forms import RoleLoginForm

GENERIC_LOGIN_ERROR = 'Invalid username or password for this portal.'
MAX_LOGIN_FAILURES = 5
LOGIN_FAILURE_TIMEOUT = 15 * 60  # seconds

User = get_user_model()


def _audit(request, user, action, description):
    AuditLog.objects.create(
        actor=user,
        action=action,
        model_name='User',
        object_id=user.pk if user else None,
        description=description,
        ip_address=request.META.get('REMOTE_ADDR'),
    )


def _throttle_key(request, expected_role, username):
    return (
        f'smartattend:login-fail:{expected_role}:'
        f'{request.META.get("REMOTE_ADDR", "")}:{username.lower()[:150]}'
    )


def _is_throttled(key):
    return (cache.get(key) or 0) >= MAX_LOGIN_FAILURES


def _record_failure(key):
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=LOGIN_FAILURE_TIMEOUT)


class BaseRoleLoginView(FormView):
    form_class = RoleLoginForm
    template_name = 'accounts/login.html'
    expected_role = None
    portal_label = ''

    # -- helpers ---------------------------------------------------------
    def _dashboard_path(self):
        return reverse(dashboard_url_for_role(self.expected_role))

    def _safe_next(self, request):
        candidate = request.POST.get('next') or request.GET.get('next') or ''
        if candidate and url_has_allowed_host_and_scheme(
            candidate, allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ) and (
            candidate.startswith(self._dashboard_path())
            # Students land back on the scanned QR session after login.
            or (self.expected_role == User.Role.STUDENT
                and candidate.startswith('/attendance/scan/'))
        ):
            return candidate
        return self._dashboard_path()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            portal_label=self.portal_label,
            expected_role=self.expected_role,
            next_url=self.request.GET.get('next', ''),
        )
        return context

    # -- auth state ------------------------------------------------------
    def get(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(dashboard_url_for_role(request.user.role))
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(dashboard_url_for_role(request.user.role))

        username = (request.POST.get('username') or '').strip()
        key = _throttle_key(request, self.expected_role, username)

        form = self.get_form()
        if username and _is_throttled(key):
            form.add_error(
                None,
                'Too many failed attempts. Please try again in a few minutes.',
            )
            return self.render_to_response(self.get_context_data(form=form))

        if form.is_valid():
            user = form.get_user()
            if user.role == self.expected_role:
                django_login(request, user)  # rotates session key
                cache.delete(key)
                _audit(request, user, 'auth.login', f'Logged in via {self.portal_label} portal')
                return redirect(self._safe_next(request))
            # Correct credentials, wrong portal: do not log in, say nothing
            # that reveals the account's real role.
            if username:
                _record_failure(key)
            form.add_error(None, GENERIC_LOGIN_ERROR)
            return self.render_to_response(self.get_context_data(form=form))

        if username:
            _record_failure(key)
        # Replace field/auth errors with a single generic message so a
        # response never reveals whether the username exists.
        form.errors.clear()
        form.add_error(None, GENERIC_LOGIN_ERROR)
        return self.render_to_response(self.get_context_data(form=form))


class StudentLoginView(BaseRoleLoginView):
    expected_role = User.Role.STUDENT
    portal_label = 'Student'


class FacultyLoginView(BaseRoleLoginView):
    expected_role = User.Role.FACULTY
    portal_label = 'Faculty'


class HODLoginView(BaseRoleLoginView):
    expected_role = User.Role.HOD
    portal_label = 'HOD'


class AdminLoginView(BaseRoleLoginView):
    expected_role = User.Role.ADMIN
    portal_label = 'Admin'


def login_select(request):
    """Generic /accounts/login/ — choose a portal (or jump to dashboard)."""
    if request.user.is_authenticated:
        return redirect(dashboard_url_for_role(request.user.role))
    return render(request, 'accounts/login_select.html')


class RoleLogoutView(LogoutView):
    """POST-only logout (CSRF-protected form in the navbar).

    Django 4.2's LogoutView still accepts GET, so POST-only is enforced
    explicitly here: a bare link/prefetch must never end a session.
    """

    http_method_names = ['post']
    next_page = 'home'

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            _audit(request, request.user, 'auth.logout', 'Logged out')
        return super().dispatch(request, *args, **kwargs)
