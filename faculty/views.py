"""Admin-only faculty & HOD account management.

Every view requires role=ADMIN (accounts.decorators.role_required):
anonymous users go to the Admin login portal, other roles get 403.
Deactivation is POST-only and disables both profile and login.
"""

import csv
import json
from datetime import datetime, time as dt_time

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from academics.models import Branch, Department, Section, Semester, Subject
from accounts.decorators import role_required
from attendance.models import (
    AttendanceCorrectionRequest,
    AttendanceMethod,
    AttendanceRecord,
    AttendanceSession,
)
from attendance.services import make_qr_image_data_uri, qr_payload_url
from core.models import AuditLog
from core.utils import apply_get_filters, icontains_q, sort_and_paginate
from students.models import StudentEnrollment

from .forms import FacultyAccountForm, HODAccountForm, StartAttendanceSessionForm
from .models import FacultyProfile, HODProfile

User = get_user_model()


def _audit(request, action, profile, description):
    AuditLog.objects.create(
        actor=request.user, action=action,
        model_name=type(profile).__name__, object_id=profile.pk,
        description=description, ip_address=request.META.get('REMOTE_ADDR'),
    )


def _form_page(request, title, form, cancel_url):
    return render(request, 'management/form.html', {
        'title': title, 'form': form, 'cancel_url': cancel_url,
    })


# ---------------------------------------------------------------- faculty ---
@role_required(User.Role.ADMIN)
def faculty_list(request):
    qs = FacultyProfile.objects.select_related('user', 'department')
    qs = qs.filter(icontains_q(request.GET.get('q', ''), [
        'faculty_id', 'user__username', 'user__first_name', 'user__last_name',
        'user__email', 'designation',
    ]))
    qs = apply_get_filters(qs, request, {
        'department': 'department_id',
        'status': ('is_active', 'bool'),
    })
    page_obj, context = sort_and_paginate(request, qs, {
        'faculty_id': 'faculty_id',
        'name': 'user__first_name',
        'email': 'user__email',
        'department': 'department__name',
        'joined': 'date_of_joining',
        'created': 'created_at',
        'status': 'is_active',
    }, default_sort='faculty_id')
    context['departments'] = Department.objects.all()
    return render(request, 'faculty/manage_list.html', context)


@role_required(User.Role.ADMIN)
def faculty_create(request):
    if request.method == 'POST':
        form = FacultyAccountForm(request.POST, request.FILES)
        if form.is_valid():
            profile = form.save()
            _audit(request, 'faculty.created', profile,
                   f'Created faculty {profile.faculty_id}')
            messages.success(request, f'Faculty account created ({profile.faculty_id}).')
            return redirect(reverse('faculty:manage_list'))
    else:
        form = FacultyAccountForm()
    return _form_page(request, 'Create Faculty Account', form,
                      reverse('faculty:manage_list'))


@role_required(User.Role.ADMIN)
def faculty_edit(request, pk):
    profile = get_object_or_404(FacultyProfile, pk=pk)
    if request.method == 'POST':
        form = FacultyAccountForm(request.POST, request.FILES, instance=profile)
        if form.is_valid():
            form.save()
            _audit(request, 'faculty.updated', profile,
                   f'Updated faculty {profile.faculty_id}')
            messages.success(request, 'Faculty details updated.')
            return redirect(reverse('faculty:manage_list'))
    else:
        form = FacultyAccountForm(instance=profile)
    return _form_page(request, f'Edit Faculty — {profile.faculty_id}', form,
                      reverse('faculty:manage_list'))


@role_required(User.Role.ADMIN)
@require_POST
@transaction.atomic
def faculty_toggle_active(request, pk):
    profile = get_object_or_404(
        FacultyProfile.objects.select_related('user'), pk=pk
    )
    new_state = not profile.is_active
    profile.is_active = new_state
    profile.save(update_fields=['is_active', 'updated_at'])
    profile.user.is_active = new_state
    profile.user.save(update_fields=['is_active'])
    _audit(request, 'faculty.activated' if new_state else 'faculty.deactivated',
           profile, f'Faculty {profile.faculty_id} {"activated" if new_state else "deactivated"}')
    messages.success(
        request,
        f'Faculty {profile.faculty_id} {"activated" if new_state else "deactivated"}.',
    )
    return redirect(reverse('faculty:manage_list'))


# -------------------------------------------------------------------- HOD ---
@role_required(User.Role.ADMIN)
def hod_list(request):
    qs = HODProfile.objects.select_related('user', 'department')
    qs = qs.filter(icontains_q(request.GET.get('q', ''), [
        'user__username', 'user__first_name', 'user__last_name', 'user__email',
        'department__name', 'department__code',
    ]))
    qs = apply_get_filters(qs, request, {
        'department': 'department_id',
        'status': ('is_active', 'bool'),
    })
    page_obj, context = sort_and_paginate(request, qs, {
        'name': 'user__first_name',
        'email': 'user__email',
        'department': 'department__name',
        'appointed': 'appointed_date',
        'created': 'created_at',
        'status': 'is_active',
    }, default_sort='department')
    context['departments'] = Department.objects.all()
    return render(request, 'faculty/hod_manage_list.html', context)


@role_required(User.Role.ADMIN)
def hod_create(request):
    if request.method == 'POST':
        form = HODAccountForm(request.POST)
        if form.is_valid():
            profile = form.save()
            _audit(request, 'hod.created', profile,
                   f'Created HOD for {profile.department.code}')
            messages.success(request, f'HOD account created for {profile.department}.')
            return redirect(reverse('faculty:hod_manage_list'))
    else:
        form = HODAccountForm()
    return _form_page(request, 'Create HOD Account', form,
                      reverse('faculty:hod_manage_list'))


@role_required(User.Role.ADMIN)
def hod_edit(request, pk):
    profile = get_object_or_404(HODProfile, pk=pk)
    if request.method == 'POST':
        form = HODAccountForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            _audit(request, 'hod.updated', profile,
                   f'Updated HOD for {profile.department.code}')
            messages.success(request, 'HOD details updated.')
            return redirect(reverse('faculty:hod_manage_list'))
    else:
        form = HODAccountForm(instance=profile)
    return _form_page(request, f'Edit HOD — {profile.department.code}', form,
                      reverse('faculty:hod_manage_list'))


@role_required(User.Role.ADMIN)
@require_POST
@transaction.atomic
def hod_toggle_active(request, pk):
    profile = get_object_or_404(HODProfile.objects.select_related('user'), pk=pk)
    new_state = not profile.is_active
    profile.is_active = new_state
    profile.save(update_fields=['is_active', 'updated_at'])
    profile.user.is_active = new_state
    profile.user.save(update_fields=['is_active'])
    _audit(request, 'hod.deactivated' if not new_state else 'hod.activated',
           profile, f'HOD ({profile.department.code}) toggled')
    messages.success(request, 'HOD account updated.')
    return redirect(reverse('faculty:hod_manage_list'))


# ---------------------------------------------------------------------------
# Faculty dashboard: attendance sessions & historical reports.
# (The dashboard page itself is dashboard:faculty_dashboard; these are its
# session actions, in the faculty app.)
# ---------------------------------------------------------------------------
def _faculty_profile(request):
    return getattr(request.user, 'faculty_profile', None)


def _session_audit(request, action, session, description):
    AuditLog.objects.create(
        actor=request.user, action=action, model_name='AttendanceSession',
        object_id=session.pk, description=description,
        ip_address=request.META.get('REMOTE_ADDR'),
    )


def _can_access_session(request, session):
    """Owner faculty or admin; other faculty get 403."""
    if request.user.role == User.Role.ADMIN:
        return True
    profile = _faculty_profile(request)
    return profile is not None and session.conducted_by_id == profile.pk


@role_required(User.Role.FACULTY)
def faculty_dashboard_alias(request):
    return redirect(reverse('dashboard:faculty_dashboard'))


@role_required(User.Role.FACULTY)
def session_start(request):
    profile = _faculty_profile(request)
    if profile is None:
        return render(request, '403.html', status=403)
    if request.method != 'POST':
        return redirect(f"{reverse('dashboard:faculty_dashboard')}#start-session")
    form = StartAttendanceSessionForm(profile, request.POST)
    if form.is_valid():
        session = form.save()
        _session_audit(request, 'attendance.session_started', session,
                       f'Started session for {session.class_assignment}')
        messages.success(request, 'Attendance session started.')
        return redirect(reverse('faculty:session_detail', args=[session.pk]))
    # Re-render the dashboard with the bound form + all real counts.
    from dashboard.views import faculty_dashboard_context

    return render(
        request, 'dashboard/faculty.html',
        faculty_dashboard_context(request, start_form=form), status=200,
    )


@role_required(User.Role.FACULTY)
def session_detail(request, pk):
    session = get_object_or_404(
        AttendanceSession.objects.select_related(
            'class_assignment', 'class_assignment__subject',
            'class_assignment__section', 'class_assignment__section__branch',
            'class_assignment__section__semester', 'conducted_by',
            'conducted_by__user',
        ),
        pk=pk,
    )
    if not _can_access_session(request, session):
        return render(request, '403.html', status=403)

    assignment = session.class_assignment
    enrollments = (
        StudentEnrollment.objects.filter(
            section=assignment.section,
            semester=assignment.section.semester,
            is_active=True,
        )
        .select_related('student', 'student__user')
    )
    enrollments = enrollments.filter(icontains_q(request.GET.get('q', ''), [
        'student__usn', 'student__user__first_name',
        'student__user__last_name', 'student__user__email',
    ])).order_by('student__usn')

    records_by_student = {
        record.student_id: record for record in session.records.select_related('student')
    }
    rows = [
        {'enrollment': e, 'record': records_by_student.get(e.student_id)}
        for e in enrollments
    ]
    counts = {
        status: session.records.filter(status=status).count()
        for status in (
            AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.ABSENT,
            AttendanceRecord.Status.LATE, AttendanceRecord.Status.EXCUSED,
        )
    }
    counts['not_marked'] = sum(1 for row in rows if row['record'] is None)
    counts['enrolled'] = enrollments.count()

    qr_image = None
    if (
        session.method == AttendanceMethod.QR
        and session.is_qr_session
        and session.status == AttendanceSession.Status.ONGOING
        and not session.qr_is_expired()
    ):
        qr_image = make_qr_image_data_uri(qr_payload_url(request, session))

    return render(request, 'faculty/session_detail.html', {
        'session': session, 'rows': rows, 'counts': counts,
        'q': request.GET.get('q', ''),
        'qr_image': qr_image,
        'qr_expired': session.method == AttendanceMethod.QR and session.qr_is_expired(),
    })


@role_required(User.Role.FACULTY)
@require_POST
def session_close(request, pk):
    profile = _faculty_profile(request)
    if profile is None:
        return render(request, '403.html', status=403)
    session = get_object_or_404(AttendanceSession, pk=pk)
    if session.conducted_by_id != profile.pk:
        return render(request, '403.html', status=403)
    if session.status == AttendanceSession.Status.COMPLETED:
        messages.info(request, 'This session is already closed.')
        return redirect(reverse('faculty:session_detail', args=[session.pk]))
    if session.status == AttendanceSession.Status.CANCELLED:
        messages.error(request, 'A cancelled session cannot be closed.')
        return redirect(reverse('faculty:session_detail', args=[session.pk]))

    now_local = timezone.localtime()
    start_dt = datetime.combine(session.date, session.start_time)
    if start_dt > now_local.replace(tzinfo=None):
        messages.error(request, 'This session starts in the future and cannot be closed yet.')
        return redirect(reverse('faculty:session_detail', args=[session.pk]))
    session.end_time = (
        now_local.time() if session.date == now_local.date()
        else dt_time(23, 59)
    )
    if session.end_time <= session.start_time:
        session.end_time = dt_time(23, 59) if session.start_time < dt_time(23, 59) else session.start_time
    with transaction.atomic():
        session.status = AttendanceSession.Status.COMPLETED
        session.save(update_fields=['end_time', 'status', 'updated_at'])
        # Finalize: every actively enrolled student without a record
        # becomes ABSENT. Already-marked students are untouched, and
        # the unique constraint makes this idempotent.
        assignment = session.class_assignment
        enrolled_ids = list(
            StudentEnrollment.objects.filter(
                section=assignment.section,
                semester=assignment.section.semester,
                is_active=True,
            ).values_list('student_id', flat=True)
        )
        recorded_ids = set(
            session.records.values_list('student_id', flat=True)
        )
        absent_ids = [sid for sid in enrolled_ids if sid not in recorded_ids]
        AttendanceRecord.objects.bulk_create(
            [
                AttendanceRecord(
                    session=session, student_id=sid,
                    status=AttendanceRecord.Status.ABSENT,
                    method=AttendanceMethod.MANUAL, marked_by=request.user,
                )
                for sid in absent_ids
            ],
            ignore_conflicts=True,
        )
        _session_audit(
            request, 'attendance.session_closed', session,
            f'Closed session for {session.class_assignment}; '
            f'{len(absent_ids)} student(s) marked absent',
        )
    messages.success(
        request,
        f'Attendance session closed. {len(absent_ids)} student(s) marked absent.',
    )
    return redirect(reverse('faculty:session_detail', args=[session.pk]))


@role_required(User.Role.FACULTY)
def attendance_reports(request):
    profile = _faculty_profile(request)
    if profile is None:
        return render(request, '403.html', status=403)

    sessions = AttendanceSession.objects.filter(conducted_by=profile).select_related(
        'class_assignment', 'class_assignment__subject',
        'class_assignment__section', 'class_assignment__section__branch',
        'class_assignment__section__semester',
    )
    sessions = sessions.filter(icontains_q(request.GET.get('q', ''), [
        'class_assignment__subject__code', 'class_assignment__subject__name',
        'class_assignment__section__name', 'class_assignment__section__branch__code',
        'topic', 'room',
    ]))
    sessions = apply_get_filters(sessions, request, {
        'subject': 'class_assignment__subject_id',
        'branch': 'class_assignment__section__branch_id',
        'semester': 'class_assignment__section__semester_id',
        'section': 'class_assignment__section_id',
        'status': 'status',
        'date_from': 'date__gte',
        'date_to': 'date__lte',
    })
    if 'sort' not in request.GET:
        request.GET = request.GET.copy()
        request.GET['sort'] = 'date'
        request.GET['dir'] = 'desc'

    by_assignment = list(
        sessions.values(
            'class_assignment__subject__code', 'class_assignment__subject__name',
            'class_assignment__section__name',
            'class_assignment__section__branch__code',
            'class_assignment__section__semester__semester_number',
            'class_assignment__section__semester__academic_year',
        ).annotate(
            session_count=Count('pk', distinct=True),
            total_records=Count('records', distinct=True),
            present_count=Count(
                'records', distinct=True,
                filter=Q(records__status=AttendanceRecord.Status.PRESENT)),
            absent_count=Count(
                'records', distinct=True,
                filter=Q(records__status=AttendanceRecord.Status.ABSENT)),
        ).order_by('class_assignment__subject__code')
    )
    for row in by_assignment:
        row['attendance_percentage'] = (
            round(100 * row['present_count'] / row['total_records'], 1)
            if row['total_records'] else None
        )

    by_date = list(
        sessions.values('date').annotate(
            session_count=Count('pk', distinct=True),
            attended_count=Count(
                'records', distinct=True,
                filter=Q(records__status__in=[
                    AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE])),
            absent_count=Count(
                'records', distinct=True,
                filter=Q(records__status=AttendanceRecord.Status.ABSENT)),
        ).order_by('date')
    )

    page_obj, context = sort_and_paginate(request, sessions, {
        'date': 'date', 'subject': 'class_assignment__subject__code',
        'section': 'class_assignment__section__name',
        'status': 'status', 'created': 'created_at',
    }, default_sort='date')
    context.update(
        by_assignment=by_assignment,
        total_sessions=sessions.count(),
        completed_sessions=sessions.filter(
            status=AttendanceSession.Status.COMPLETED).count(),
        ongoing_sessions=sessions.filter(
            status=AttendanceSession.Status.ONGOING).count(),
        total_records=AttendanceRecord.objects.filter(session__in=sessions).count(),
        subjects=Subject.objects.filter(
            pk__in=profile.class_assignments.values('subject_id')).distinct(),
        branches=Branch.objects.filter(
            pk__in=profile.class_assignments.values('section__branch_id')).distinct(),
        semesters=Semester.objects.filter(
            pk__in=profile.class_assignments.values('section__semester_id')).distinct(),
        status_choices=AttendanceSession.Status.choices,
        by_date_json=json.dumps({
            'labels': [row['date'].isoformat() for row in by_date],
            'attended': [row['attended_count'] for row in by_date],
            'absent': [row['absent_count'] for row in by_date],
            'sessions': [row['session_count'] for row in by_date],
        }),
    )
    return render(request, 'faculty/reports.html', context)


@role_required(User.Role.FACULTY)
def enrolled_students(request):
    """Students in the faculty member's assigned sections only (with USNs)."""
    profile = _faculty_profile(request)
    if profile is None:
        return render(request, '403.html', status=403)
    assignments = profile.class_assignments.filter(is_active=True)
    qs = StudentEnrollment.objects.filter(
        is_active=True,
        section_id__in=assignments.values('section_id'),
        semester_id__in=assignments.values('section__semester_id'),
    ).select_related(
        'student', 'student__user', 'section', 'section__branch', 'semester')
    qs = qs.filter(icontains_q(request.GET.get('q', ''), [
        'student__usn', 'student__user__first_name',
        'student__user__last_name', 'student__user__email',
    ]))
    qs = apply_get_filters(qs, request, {
        'subject': 'section__class_assignments__subject_id',
        'section': 'section_id',
        'semester': 'semester_id',
    }).distinct()
    page_obj, context = sort_and_paginate(request, qs, {
        'student': 'student__usn',
        'name': 'student__user__first_name',
        'section': 'section__name',
        'semester': 'semester__semester_number',
        'enrolled': 'enrolled_at',
    }, default_sort='student')
    # Subjects this faculty teaches per section (for display/filter labels).
    subjects_by_section = {}
    for a in assignments.select_related('subject', 'section'):
        subjects_by_section.setdefault(a.section_id, []).append(a.subject)
    for enrollment in page_obj:
        enrollment.subject_labels = subjects_by_section.get(enrollment.section_id, [])
    context.update({
        'subjects_by_section': subjects_by_section,
        'subjects': Subject.objects.filter(
            pk__in=assignments.values('subject_id')).distinct(),
        'sections': Section.objects.filter(
            pk__in=assignments.values('section_id')).distinct(),
        'semesters': Semester.objects.filter(
            pk__in=assignments.values('section__semester_id')).distinct(),
    })
    return render(request, 'faculty/enrolled_students.html', context)


@role_required(User.Role.FACULTY)
def export_attendance_csv(request):
    """CSV export of the faculty member's own attendance records.

    Same filters as the reports page (q/subject/branch/semester/section/
    status/date_from/date_to). Coordinates are never included.
    """
    profile = _faculty_profile(request)
    if profile is None:
        return render(request, '403.html', status=403)
    records = AttendanceRecord.objects.filter(
        session__conducted_by=profile
    ).select_related(
        'student', 'student__user', 'session', 'session__class_assignment',
        'session__class_assignment__subject', 'session__class_assignment__section',
        'session__class_assignment__section__branch',
        'session__class_assignment__section__semester',
    )
    records = records.filter(icontains_q(request.GET.get('q', ''), [
        'student__usn', 'student__user__first_name', 'student__user__last_name',
        'session__class_assignment__subject__code',
        'session__class_assignment__subject__name',
    ]))
    records = apply_get_filters(records, request, {
        'subject': 'session__class_assignment__subject_id',
        'branch': 'session__class_assignment__section__branch_id',
        'semester': 'session__class_assignment__section__semester_id',
        'section': 'session__class_assignment__section_id',
        'status': 'status',
        'date_from': 'session__date__gte',
        'date_to': 'session__date__lte',
    }).order_by('session__date', 'session__start_time', 'student__usn')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="faculty_attendance_report.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'Date', 'Start Time', 'Subject Code', 'Subject Name', 'Branch',
        'Semester', 'Section', 'USN', 'Student Name', 'Status', 'Method',
        'Marked At',
    ])
    for record in records.iterator():
        session = record.session
        assignment = session.class_assignment
        writer.writerow([
            session.date.isoformat(), session.start_time.strftime('%H:%M'),
            assignment.subject.code, assignment.subject.name,
            assignment.section.branch.code,
            assignment.section.semester.semester_number,
            assignment.section.name,
            record.student.usn,
            record.student.user.get_full_name() or record.student.user.username,
            record.get_status_display(), record.get_method_display(),
            record.marked_at.isoformat() if record.marked_at else '',
        ])
    return response


# -- HOD correction review -----------------------------------------------------
def _hod_scope_department(request):
    """HOD profile's department, or None for the admin super-role view."""
    profile = getattr(request.user, 'hod_profile', None)
    return profile.department if profile else None


def _correction_queryset(request):
    department = _hod_scope_department(request)
    qs = AttendanceCorrectionRequest.objects.select_related(
        'student', 'student__user', 'requested_by', 'reviewed_by', 'record',
        'record__session', 'record__session__class_assignment',
        'record__session__class_assignment__subject',
        'record__session__class_assignment__section',
    )
    if department is not None:
        qs = qs.filter(
            record__session__class_assignment__subject__department=department)
    return qs


@role_required(User.Role.HOD)
def hod_corrections(request):
    qs = _correction_queryset(request)
    status_filter = request.GET.get('status', '')
    if status_filter in dict(AttendanceCorrectionRequest.Status.choices):
        qs = qs.filter(status=status_filter)
    page_obj, context = sort_and_paginate(request, qs, {
        'created': 'created_at', 'student': 'student__usn',
        'subject': 'record__session__class_assignment__subject__code',
        'status': 'status',
    }, default_sort='created')
    context['current_status'] = status_filter
    context['status_choices'] = AttendanceCorrectionRequest.Status.choices
    context['pending_count'] = _correction_queryset(request).filter(
        status=AttendanceCorrectionRequest.Status.PENDING).count()
    return render(request, 'faculty/hod_corrections.html', context)


def _review_correction(request, pk, approve):
    correction = get_object_or_404(
        AttendanceCorrectionRequest.objects.select_related(
            'record', 'record__session__class_assignment__subject'),
        pk=pk,
    )
    department = _hod_scope_department(request)
    if department is not None and correction.department.pk != department.pk:
        return render(request, '403.html', status=403)
    if correction.status != AttendanceCorrectionRequest.Status.PENDING:
        messages.info(request, 'This correction request has already been reviewed.')
        return redirect(reverse('faculty:hod_corrections'))
    note = (request.POST.get('review_note') or '').strip()
    with transaction.atomic():
        correction.status = (
            AttendanceCorrectionRequest.Status.APPROVED if approve
            else AttendanceCorrectionRequest.Status.REJECTED
        )
        correction.reviewed_by = request.user
        correction.reviewed_at = timezone.now()
        correction.review_note = note
        correction.save(update_fields=[
            'status', 'reviewed_by', 'reviewed_at', 'review_note', 'updated_at'])
        if approve:
            record = correction.record
            record.status = correction.requested_status
            record.method = AttendanceMethod.MANUAL
            record.marked_by = request.user
            record.save(update_fields=['status', 'method', 'marked_by', 'updated_at'])
        AuditLog.objects.create(
            actor=request.user,
            action='attendance.correction_approved' if approve else 'attendance.correction_rejected',
            model_name='AttendanceCorrectionRequest', object_id=correction.pk,
            description=(
                f'Correction {"approved" if approve else "rejected"} for '
                f'{correction.student.usn} -> {correction.get_requested_status_display()}'
            ),
            metadata={'record_id': correction.record_id},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
    messages.success(
        request,
        'Correction approved and attendance updated.' if approve
        else 'Correction request rejected.',
    )
    return redirect(reverse('faculty:hod_corrections'))


@role_required(User.Role.HOD)
@require_POST
def hod_correction_approve(request, pk):
    return _review_correction(request, pk, approve=True)


@role_required(User.Role.HOD)
@require_POST
def hod_correction_reject(request, pk):
    return _review_correction(request, pk, approve=False)
