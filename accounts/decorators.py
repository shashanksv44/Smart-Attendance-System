"""Role-based access control for backend views.

Usage:
    @role_required('FACULTY')
    def faculty_page(request): ...

Rules:
- Anonymous users are redirected to the login portal of the *first*
  required role, with a safe ``next`` back to the requested page.
- Authenticated users with a wrong role get HTTP 403 (fail closed).
- ADMIN is a super-role: admins may open STUDENT/FACULTY/HOD pages
  (complete management access), but only ADMIN can open ADMIN pages.
"""

from functools import wraps
from urllib.parse import urlencode

from django.shortcuts import redirect, render
from django.urls import reverse

from django.contrib.auth import get_user_model

# role value -> login url name (accounts namespace)
LOGIN_URLS = {
    'STUDENT': 'accounts:student_login',
    'FACULTY': 'accounts:faculty_login',
    'HOD': 'accounts:hod_login',
    'ADMIN': 'accounts:admin_login',
}

# role value -> dashboard url name (dashboard namespace)
DASHBOARD_URLS = {
    'STUDENT': 'dashboard:student_dashboard',
    'FACULTY': 'dashboard:faculty_dashboard',
    'HOD': 'dashboard:hod_dashboard',
    'ADMIN': 'dashboard:admin_dashboard',
}


def dashboard_url_for_role(role):
    return DASHBOARD_URLS.get(role, 'dashboard:home')


def role_required(*roles, allow_admin=True):
    if not roles:
        raise ValueError('role_required() needs at least one role.')

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                login_path = reverse(LOGIN_URLS.get(roles[0], 'accounts:login'))
                query = urlencode({'next': request.get_full_path()})
                return redirect(f'{login_path}?{query}')

            is_admin = getattr(user, 'role', None) == get_user_model().Role.ADMIN
            if user.role in roles or (allow_admin and is_admin):
                return view_func(request, *args, **kwargs)

            return render(request, '403.html', status=403)

        return wrapper

    return decorator
