"""Admin-only academic structure management.

Departments, branches, semesters, sections, subjects and class
assignments share one small CRUD helper set here; each public view is
wrapped in role_required('ADMIN') so non-admins get 403 / login redirect.
Deactivation (is_active toggle) is used instead of hard deletes because
these objects are referenced by profiles/enrollments (PROTECT/CASCADE).
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.decorators import role_required
from core.models import AuditLog
from core.utils import apply_get_filters, icontains_q, sort_and_paginate
from faculty.models import FacultyProfile

from .forms import (
    BranchForm,
    ClassAssignmentForm,
    DepartmentForm,
    SectionForm,
    SemesterForm,
    SubjectForm,
)
from .models import (
    Branch,
    ClassAssignment,
    Department,
    Section,
    Semester,
    Subject,
)

User = get_user_model()
ADMIN = User.Role.ADMIN


# -- shared helpers -----------------------------------------------------------
def _audit(request, action, obj, description):
    AuditLog.objects.create(
        actor=request.user, action=action, model_name=type(obj).__name__,
        object_id=obj.pk, description=description,
        ip_address=request.META.get('REMOTE_ADDR'),
    )


def _filtered_list(request, queryset, query, filters, template, sortable,
                   default_sort, extra=None):
    qs = queryset.filter(query) if query else queryset
    qs = apply_get_filters(qs, request, filters)
    page_obj, context = sort_and_paginate(request, qs, sortable, default_sort)
    if extra:
        context.update(extra)
    return render(request, template, context)


def _form_page(request, title, form, cancel_url):
    return render(request, 'management/form.html', {
        'title': title, 'form': form, 'cancel_url': cancel_url,
    })


def _create(request, form_class, list_name, title, label):
    if request.method == 'POST':
        form = form_class(request.POST)
        if form.is_valid():
            obj = form.save()
            _audit(request, f'{label}.created', obj, f'Created {label}: {obj}')
            messages.success(request, f'{label.title()} created.')
            return redirect(reverse(list_name))
    else:
        form = form_class()
    return _form_page(request, title, form, reverse(list_name))


def _edit(request, model, pk, form_class, list_name, title, label):
    obj = get_object_or_404(model, pk=pk)
    if request.method == 'POST':
        form = form_class(request.POST, instance=obj)
        if form.is_valid():
            obj = form.save()
            _audit(request, f'{label}.updated', obj, f'Updated {label}: {obj}')
            messages.success(request, f'{label.title()} updated.')
            return redirect(reverse(list_name))
    else:
        form = form_class(instance=obj)
    return _form_page(request, title, form, reverse(list_name))


def _toggle(request, model, pk, list_name, label):
    obj = get_object_or_404(model, pk=pk)
    obj.is_active = not obj.is_active
    obj.save(update_fields=['is_active', 'updated_at'])
    _audit(request, f'{label}.toggled', obj, f'{label} active={obj.is_active}')
    messages.success(request, f'{label.title()} {"activated" if obj.is_active else "deactivated"}.')
    return redirect(reverse(list_name))


# -- departments ---------------------------------------------------------------
@role_required(ADMIN)
def department_list(request):
    return _filtered_list(
        request,
        Department.objects.all(),
        icontains_q(request.GET.get('q', ''), ['name', 'code', 'description']),
        {'status': ('is_active', 'bool')},
        'academics/department_list.html',
        {'name': 'name', 'code': 'code', 'created': 'created_at', 'status': 'is_active'},
        'name',
    )


@role_required(ADMIN)
def department_create(request):
    return _create(request, DepartmentForm, 'academics:department_list',
                   'Create Department', 'department')


@role_required(ADMIN)
def department_edit(request, pk):
    return _edit(request, Department, pk, DepartmentForm,
                 'academics:department_list', 'Edit Department', 'department')


@role_required(ADMIN)
@require_POST
def department_toggle_active(request, pk):
    return _toggle(request, Department, pk, 'academics:department_list', 'department')


# -- branches ---------------------------------------------------------------------
@role_required(ADMIN)
def branch_list(request):
    return _filtered_list(
        request,
        Branch.objects.select_related('department'),
        icontains_q(request.GET.get('q', ''), ['name', 'code', 'department__name', 'department__code']),
        {'department': 'department_id', 'status': ('is_active', 'bool')},
        'academics/branch_list.html',
        {'code': 'code', 'name': 'name', 'department': 'department__name', 'status': 'is_active'},
        'code',
        {'departments': Department.objects.all()},
    )


@role_required(ADMIN)
def branch_create(request):
    return _create(request, BranchForm, 'academics:branch_list', 'Create Branch', 'branch')


@role_required(ADMIN)
def branch_edit(request, pk):
    return _edit(request, Branch, pk, BranchForm, 'academics:branch_list',
                 'Edit Branch', 'branch')


@role_required(ADMIN)
@require_POST
def branch_toggle_active(request, pk):
    return _toggle(request, Branch, pk, 'academics:branch_list', 'branch')


# -- semesters ----------------------------------------------------------------------
@role_required(ADMIN)
def semester_list(request):
    q = request.GET.get('q', '').strip()
    query = Q()
    if q:
        query |= Q(academic_year__icontains=q)
        if q.isdigit():
            query |= Q(semester_number=int(q))
    return _filtered_list(
        request,
        Semester.objects.all(),
        query,
        {'status': ('is_active', 'bool'), 'academic_year': 'academic_year'},
        'academics/semester_list.html',
        {'year': 'academic_year', 'number': 'semester_number',
         'created': 'created_at', 'status': 'is_active'},
        'year',
        {'academic_years': Semester.objects.values_list(
            'academic_year', flat=True).distinct().order_by('academic_year')},
    )


@role_required(ADMIN)
def semester_create(request):
    return _create(request, SemesterForm, 'academics:semester_list',
                   'Create Semester', 'semester')


@role_required(ADMIN)
def semester_edit(request, pk):
    return _edit(request, Semester, pk, SemesterForm, 'academics:semester_list',
                 'Edit Semester', 'semester')


@role_required(ADMIN)
@require_POST
def semester_toggle_active(request, pk):
    return _toggle(request, Semester, pk, 'academics:semester_list', 'semester')


# -- sections -------------------------------------------------------------------------
@role_required(ADMIN)
def section_list(request):
    return _filtered_list(
        request,
        Section.objects.select_related('branch', 'branch__department', 'semester'),
        icontains_q(request.GET.get('q', ''), [
            'name', 'branch__code', 'branch__name', 'semester__academic_year']),
        {'department': 'branch__department_id', 'branch': 'branch_id',
         'semester': 'semester_id', 'status': ('is_active', 'bool')},
        'academics/section_list.html',
        {'name': 'name', 'branch': 'branch__code', 'semester': 'semester__semester_number',
         'capacity': 'capacity', 'status': 'is_active'},
        'branch',
        {'departments': Department.objects.all(),
         'branches': Branch.objects.all(),
         'semesters': Semester.objects.all()},
    )


@role_required(ADMIN)
def section_create(request):
    return _create(request, SectionForm, 'academics:section_list', 'Create Section', 'section')


@role_required(ADMIN)
def section_edit(request, pk):
    return _edit(request, Section, pk, SectionForm, 'academics:section_list',
                 'Edit Section', 'section')


@role_required(ADMIN)
@require_POST
def section_toggle_active(request, pk):
    return _toggle(request, Section, pk, 'academics:section_list', 'section')


# -- subjects ----------------------------------------------------------------------------
@role_required(ADMIN)
def subject_list(request):
    return _filtered_list(
        request,
        Subject.objects.select_related('department'),
        icontains_q(request.GET.get('q', ''), ['code', 'name', 'department__name', 'department__code']),
        {'department': 'department_id', 'semester_number': 'semester_number',
         'status': ('is_active', 'bool')},
        'academics/subject_list.html',
        {'code': 'code', 'name': 'name', 'department': 'department__name',
         'semester': 'semester_number', 'credits': 'credits', 'status': 'is_active'},
        'code',
        {'departments': Department.objects.all()},
    )


@role_required(ADMIN)
def subject_create(request):
    return _create(request, SubjectForm, 'academics:subject_list', 'Create Subject', 'subject')


@role_required(ADMIN)
def subject_edit(request, pk):
    return _edit(request, Subject, pk, SubjectForm, 'academics:subject_list',
                 'Edit Subject', 'subject')


@role_required(ADMIN)
@require_POST
def subject_toggle_active(request, pk):
    return _toggle(request, Subject, pk, 'academics:subject_list', 'subject')


# -- class assignments (assign subjects to faculty) -----------------------------------------
@role_required(ADMIN)
def assignment_list(request):
    return _filtered_list(
        request,
        ClassAssignment.objects.select_related(
            'faculty', 'faculty__user', 'subject', 'section', 'section__branch',
            'section__semester',
        ),
        icontains_q(request.GET.get('q', ''), [
            'faculty__faculty_id', 'faculty__user__first_name',
            'faculty__user__last_name', 'subject__code', 'subject__name',
            'section__name', 'section__branch__code',
        ]),
        {'faculty': 'faculty_id', 'subject': 'subject_id', 'section': 'section_id',
         'department': 'subject__department_id', 'semester': 'section__semester_id',
         'status': ('is_active', 'bool')},
        'academics/assignment_list.html',
        {'faculty': 'faculty__faculty_id', 'subject': 'subject__code',
         'section': 'section__name', 'assigned': 'assigned_at', 'status': 'is_active'},
        'subject',
        {'departments': Department.objects.all(),
         'semesters': Semester.objects.all(),
         'subjects': Subject.objects.all(),
         'sections': Section.objects.all(),
         'faculties': FacultyProfile.objects.all()},
    )


@role_required(ADMIN)
def assignment_create(request):
    return _create(request, ClassAssignmentForm, 'academics:assignment_list',
                   'Assign Subject to Faculty', 'class assignment')


@role_required(ADMIN)
def assignment_edit(request, pk):
    return _edit(request, ClassAssignment, pk, ClassAssignmentForm,
                 'academics:assignment_list', 'Edit Class Assignment', 'class assignment')


@role_required(ADMIN)
@require_POST
def assignment_toggle_active(request, pk):
    return _toggle(request, ClassAssignment, pk, 'academics:assignment_list', 'class assignment')
