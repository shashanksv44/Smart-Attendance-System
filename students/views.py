import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from academics.models import Branch, Department, Section, Semester
from accounts.decorators import dashboard_url_for_role, role_required
from core.models import AuditLog
from core.utils import apply_get_filters, icontains_q, sort_and_paginate

from .face import REQUIRED_FACE_SAMPLES
from .forms import StudentEnrollmentForm, StudentProfileEditForm, StudentRegistrationForm
from .models import StudentEnrollment

User = get_user_model()


def register_student(request):
    """Public student registration with live face enrolment.

    Already-authenticated users are sent to their own dashboard instead.
    On success the account is created in one transaction (user + profile
    + enrollment + face samples) and the student is sent to Student Login
    — registration never logs the user in automatically.
    """
    if request.user.is_authenticated:
        return redirect(dashboard_url_for_role(request.user.role))

    if request.method == 'POST':
        form = StudentRegistrationForm(request.POST)
        if form.is_valid():
            profile = form.save()
            AuditLog.objects.create(
                actor=profile.user, action='student.registered',
                model_name='StudentProfile', object_id=profile.pk,
                description=f'Student registered with USN {profile.usn} '
                            f'({REQUIRED_FACE_SAMPLES} face samples)',
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(
                request, 'Registration successful. Please login with your USN and password.'
            )
            return redirect(reverse('accounts:student_login'))
    else:
        form = StudentRegistrationForm()

    # Section choices cascade in the browser; this JSON drives that.
    sections_json = json.dumps([
        {
            'id': section.pk,
            'branch_id': section.branch_id,
            'semester_id': section.semester_id,
            'label': str(section),
        }
        for section in Section.objects.filter(is_active=True)
        .select_related('branch', 'semester')
    ])
    return render(request, 'students/register.html', {
        'form': form,
        'sections_json': sections_json,
        'required_face_samples': REQUIRED_FACE_SAMPLES,
    })


# ---------------------------------------------------------------------------
# Admin management: assign students to their classes (enrollments).
# ---------------------------------------------------------------------------
def _enrollment_audit(request, action, enrollment, description):
    AuditLog.objects.create(
        actor=request.user, action=action, model_name='StudentEnrollment',
        object_id=enrollment.pk, description=description,
        ip_address=request.META.get('REMOTE_ADDR'),
    )


@role_required(User.Role.ADMIN)
def enrollment_list(request):
    qs = StudentEnrollment.objects.select_related(
        'student', 'student__user', 'student__department', 'student__branch',
        'section', 'section__branch', 'semester',
    )
    qs = qs.filter(icontains_q(request.GET.get('q', ''), [
        'student__usn', 'student__user__first_name', 'student__user__last_name',
        'student__user__email', 'section__name', 'section__branch__code',
    ]))
    qs = apply_get_filters(qs, request, {
        'department': 'student__department_id',
        'branch': 'student__branch_id',
        'semester': 'semester_id',
        'section': 'section_id',
        'status': ('is_active', 'bool'),
    })
    page_obj, context = sort_and_paginate(request, qs, {
        'student': 'student__usn',
        'name': 'student__user__first_name',
        'section': 'section__name',
        'semester': 'semester__semester_number',
        'enrolled': 'enrolled_at',
        'status': 'is_active',
    }, default_sort='student')
    context.update(
        departments=Department.objects.all(),
        branches=Branch.objects.all(),
        semesters=Semester.objects.all(),
        sections=Section.objects.all(),
    )
    return render(request, 'students/enrollment_list.html', context)


def _enrollment_form_page(request, title, form):
    return render(request, 'management/form.html', {
        'title': title, 'form': form,
        'cancel_url': reverse('students:enrollment_list'),
    })


@role_required(User.Role.ADMIN)
def enrollment_create(request):
    if request.method == 'POST':
        form = StudentEnrollmentForm(request.POST)
        if form.is_valid():
            enrollment = form.save()
            _enrollment_audit(request, 'enrollment.created', enrollment,
                              f'{enrollment.student.usn} -> {enrollment.section}')
            messages.success(request, 'Student assigned to class.')
            return redirect(reverse('students:enrollment_list'))
    else:
        form = StudentEnrollmentForm()
    return _enrollment_form_page(request, 'Assign Student to Class', form)


@role_required(User.Role.ADMIN)
def enrollment_edit(request, pk):
    enrollment = get_object_or_404(StudentEnrollment, pk=pk)
    if request.method == 'POST':
        form = StudentEnrollmentForm(request.POST, instance=enrollment)
        if form.is_valid():
            enrollment = form.save()
            _enrollment_audit(request, 'enrollment.updated', enrollment,
                              f'{enrollment.student.usn} -> {enrollment.section}')
            messages.success(request, 'Class assignment updated.')
            return redirect(reverse('students:enrollment_list'))
    else:
        form = StudentEnrollmentForm(instance=enrollment)
    return _enrollment_form_page(
        request, f'Edit class — {enrollment.student.usn}', form)


@role_required(User.Role.ADMIN)
@require_POST
def enrollment_toggle_active(request, pk):
    enrollment = get_object_or_404(StudentEnrollment, pk=pk)
    enrollment.is_active = not enrollment.is_active
    enrollment.save(update_fields=['is_active', 'updated_at'])
    _enrollment_audit(request, 'enrollment.toggled', enrollment,
                      f'{enrollment.student.usn} active={enrollment.is_active}')
    messages.success(request, 'Enrollment updated.')
    return redirect(reverse('students:enrollment_list'))


@role_required(User.Role.STUDENT)
def profile_edit(request):
    """Own-profile management (identity fields stay read-only)."""
    profile = getattr(request.user, 'student_profile', None)
    if profile is None:
        return render(request, '403.html', status=403)
    if request.method == 'POST':
        form = StudentProfileEditForm(request.POST, request.FILES, profile=profile)
        if form.is_valid():
            form.save()
            AuditLog.objects.create(
                actor=request.user, action='student.profile_updated',
                model_name='StudentProfile', object_id=profile.pk,
                description=f'Student updated own profile ({profile.usn})',
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(request, 'Profile updated successfully.')
            return redirect(reverse('dashboard:student_dashboard'))
    else:
        form = StudentProfileEditForm(profile=profile)
    return render(request, 'students/profile.html', {
        'form': form, 'profile': profile,
    })
