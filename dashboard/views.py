"""Role dashboard landing pages.

Every view is protected by ``role_required`` (accounts.decorators):
anonymous -> that role's login page; wrong role -> 403; ADMIN may open
any dashboard (complete management access). The HOD dashboard only ever
queries the HOD's own department.
"""

import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, F, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from academics.models import Branch, ClassAssignment, Department, Section, Subject
from accounts.decorators import dashboard_url_for_role, role_required
from attendance.models import AttendanceMethod, AttendanceRecord, AttendanceSession
from attendance.services import make_qr_image_data_uri, qr_payload_url
from core.models import AuditLog
from core.utils import apply_get_filters, icontains_q, sort_and_paginate
from faculty.forms import StartAttendanceSessionForm
from faculty.models import FacultyProfile, HODProfile
from students.models import StudentEnrollment, StudentProfile

User = get_user_model()


def _profile(user, name):
    """Reverse OneToOne profile or None (never raises)."""
    return getattr(user, name, None)


@login_required
def dashboard_home(request):
    """Dispatch to the landing page for the logged-in user's role."""
    return redirect(dashboard_url_for_role(request.user.role))


@role_required(User.Role.STUDENT)
def student_dashboard(request):
    """Student analytics from real records.

    Percentages use *finalized* classes only:
        attendance % = attended / finalized classes conducted * 100
    where attended = PRESENT or LATE records in COMPLETED sessions the
    student was enrolled in, and missed = conducted - attended.
    """
    from django.conf import settings

    threshold = float(getattr(settings, 'ATTENDANCE_SHORTAGE_PERCENTAGE', 75))
    profile = _profile(request.user, 'student_profile')
    context = {
        'profile': profile,
        'enrollment': None,
        'recent_records': [],
        'subject_stats': [],
        'absent_records': [],
        'finalized_conducted': 0,
        'classes_attended': 0,
        'classes_missed': 0,
        'overall_percentage': 0.0,
        'shortage_threshold': threshold,
        'overall_shortage': False,
        'chart_data_json': '{}',
    }
    if profile:
        context['enrollment'] = (
            profile.enrollments.filter(is_active=True)
            .select_related('section', 'semester')
            .first()
        )
        records = profile.attendance_records.select_related(
            'session', 'session__class_assignment',
            'session__class_assignment__subject',
            'session__class_assignment__section',
            'session__class_assignment__section__semester',
        )
        context.update(
            total_records=records.count(),
            present_count=records.filter(status=AttendanceRecord.Status.PRESENT).count(),
            absent_count=records.filter(status=AttendanceRecord.Status.ABSENT).count(),
            recent_records=records.order_by('-marked_at')[:10],
            absent_records=records.filter(
                status=AttendanceRecord.Status.ABSENT
            ).order_by('-session__date', '-session__start_time'),
        )

        # Finalized sessions in classes this student is/was enrolled in.
        enrollments = list(profile.enrollments.all())
        session_filter = Q()
        for e in enrollments:
            session_filter |= Q(
                class_assignment__section_id=e.section_id,
                class_assignment__section__semester_id=e.semester_id,
            )
        completed_sessions = (
            AttendanceSession.objects.filter(
                session_filter, status=AttendanceSession.Status.COMPLETED
            ).select_related(
                'class_assignment', 'class_assignment__subject',
                'class_assignment__section',
            ) if enrollments else AttendanceSession.objects.none()
        )
        completed_records = records.filter(
            session__status=AttendanceSession.Status.COMPLETED
        )
        records_by_session = {}
        for rec in completed_records:
            records_by_session.setdefault(rec.session_id, []).append(rec)

        stats_by_subject = {}
        for session in completed_sessions:
            subject = session.class_assignment.subject
            entry = stats_by_subject.setdefault(subject.pk, {
                'subject': subject, 'conducted': 0,
                'attended': 0, 'absences': 0, 'excused': 0,
            })
            entry['conducted'] += 1
            for rec in records_by_session.get(session.pk, []):
                if rec.status in (AttendanceRecord.Status.PRESENT,
                                  AttendanceRecord.Status.LATE):
                    entry['attended'] += 1
                elif rec.status == AttendanceRecord.Status.ABSENT:
                    entry['absences'] += 1
                elif rec.status == AttendanceRecord.Status.EXCUSED:
                    entry['excused'] += 1

        subject_stats = []
        for entry in sorted(stats_by_subject.values(),
                            key=lambda e: e['subject'].code):
            conducted = entry['conducted']
            percentage = round(100 * entry['attended'] / conducted, 1) if conducted else 0.0
            entry.update(
                percentage=percentage,
                shortage=bool(conducted and percentage < threshold),
                bar_class=('bg-success' if percentage >= threshold
                           else 'bg-warning' if percentage >= 60 else 'bg-danger'),
            )
            subject_stats.append(entry)

        conducted_total = completed_sessions.count() if enrollments else 0
        attended_total = sum(s['attended'] for s in subject_stats)
        overall_percentage = (
            round(100 * attended_total / conducted_total, 1) if conducted_total else 0.0
        )
        context.update(
            subject_stats=subject_stats,
            finalized_conducted=conducted_total,
            classes_attended=attended_total,
            classes_missed=conducted_total - attended_total,
            overall_percentage=overall_percentage,
            overall_shortage=bool(conducted_total and overall_percentage < threshold),
            chart_data_json=json.dumps({
                'subject_labels': [s['subject'].code for s in subject_stats],
                'subject_percentages': [s['percentage'] for s in subject_stats],
                'subject_conducted': [s['conducted'] for s in subject_stats],
                'subject_attended': [s['attended'] for s in subject_stats],
                'overall': [attended_total, conducted_total - attended_total],
                'threshold': threshold,
            }),
        )
    return render(request, 'dashboard/student.html', context)


def faculty_dashboard_context(request, start_form=None):
    """Real counts/lists for the faculty dashboard (shared with the
    session-start view so an invalid start re-renders this page)."""
    profile = _profile(request.user, 'faculty_profile')
    context = {
        'profile': profile,
        'assignments': [],
        'upcoming_sessions': [],
        'recent_sessions': [],
        'ongoing_sessions': [],
        'start_form': None,
        'assignments_json': '[]',
        'active_qr_session': None,
        'active_qr_image': None,
        'subject_stats': [],
        'enrolled_preview': [],
        'faculty_chart_data_json': '{}',
    }
    if profile:
        assignments = list(
            profile.class_assignments.filter(is_active=True)
            .select_related(
                'subject', 'subject__department', 'section', 'section__branch',
                'section__semester',
            )
            .annotate(
                enrolled_students=Count(
                    'section__student_enrollments', distinct=True,
                    filter=Q(section__student_enrollments__is_active=True),
                ),
                conducted_sessions=Count('attendance_sessions', distinct=True),
                last_session_date=Max('attendance_sessions__date'),
            )
            .order_by('subject__code', 'section__name')
        )
        sessions = AttendanceSession.objects.filter(conducted_by=profile)
        section_ids = [a.section_id for a in assignments]
        context.update(
            assignments=assignments,
            assignment_count=len(assignments),
            subject_count=len({a.subject_id for a in assignments}),
            total_enrolled_students=(
                StudentEnrollment.objects.filter(
                    section_id__in=section_ids, is_active=True,
                    semester_id=F('section__semester_id'),
                ).values('student_id').distinct().count()
            ),
            session_count=sessions.count(),
            completed_session_count=sessions.filter(
                status=AttendanceSession.Status.COMPLETED
            ).count(),
            ongoing_sessions=sessions.filter(
                status=AttendanceSession.Status.ONGOING
            ).select_related('class_assignment__subject', 'class_assignment__section')[:5],
            recent_sessions=sessions.select_related(
                'class_assignment__subject', 'class_assignment__section',
                'class_assignment__section__branch',
                'class_assignment__section__semester',
            ).order_by('-date', '-start_time')[:5],
            upcoming_sessions=sessions.filter(
                date__gte=timezone.localdate()
            ).select_related('class_assignment__subject', 'class_assignment__section')
            .order_by('date', 'start_time')[:5],
        )
        # Subject-wise finalized attendance + by-date series + enrolled preview.
        threshold = float(getattr(settings, 'ATTENDANCE_SHORTAGE_PERCENTAGE', 75))
        completed_qs = sessions.filter(status=AttendanceSession.Status.COMPLETED)
        completed_records = AttendanceRecord.objects.filter(
            session__in=completed_qs
        ).select_related('session__class_assignment__subject')
        stats_by_subject = {}
        for a in assignments:
            entry = stats_by_subject.setdefault(a.subject_id, {
                'subject': a.subject, 'conducted': 0, 'attended': 0, 'absences': 0,
            })
        for sess in completed_qs.select_related('class_assignment__subject'):
            subject = sess.class_assignment.subject
            entry = stats_by_subject.setdefault(subject.pk, {
                'subject': subject, 'conducted': 0, 'attended': 0, 'absences': 0,
            })
            entry['conducted'] += 1
        for rec in completed_records:
            entry = stats_by_subject[rec.session.class_assignment.subject_id]
            entry['total_records'] = entry.get('total_records', 0) + 1
            if rec.status in (AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE):
                entry['attended'] += 1
            elif rec.status == AttendanceRecord.Status.ABSENT:
                entry['absences'] += 1
        subject_stats = []
        for entry in sorted(stats_by_subject.values(), key=lambda e: e['subject'].code):
            subj_assignments = [a for a in assignments
                                if a.subject_id == entry['subject'].pk]
            entry['branches'] = ', '.join(sorted(
                {a.section.branch.code for a in subj_assignments}))
            entry['semesters'] = ', '.join(sorted(
                {str(a.section.semester) for a in subj_assignments}))
            entry['sections'] = ', '.join(sorted(
                {str(a.section) for a in subj_assignments}))
            subj_dates = [s.date for s in completed_qs
                          if s.class_assignment.subject_id == entry['subject'].pk]
            entry['last_session_date'] = max(subj_dates) if subj_dates else None
            conducted = entry['conducted']
            total_records = entry.get('total_records', 0)
            percentage = round(100 * entry['attended'] / total_records, 1) if total_records else 0.0
            entry.update(
                percentage=percentage,
                shortage=bool(conducted and percentage < threshold),
                bar_class=('bg-success' if percentage >= threshold
                           else 'bg-warning' if percentage >= 60 else 'bg-danger'),
            )
            subject_stats.append(entry)
        by_date_qs = completed_qs.values('date').annotate(
            attended_count=Count(
                'records', distinct=True,
                filter=Q(records__status__in=[
                    AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE])),
            absent_count=Count(
                'records', distinct=True,
                filter=Q(records__status=AttendanceRecord.Status.ABSENT)),
        ).order_by('date')
        by_date = list(by_date_qs)
        enrolled_preview = list(
            StudentEnrollment.objects.filter(
                section_id__in=section_ids, is_active=True,
                semester_id=F('section__semester_id'),
            ).select_related('student', 'student__user', 'section', 'semester')
            .order_by('student__usn')[:10]
        )
        subjects_by_section = {}
        for a in assignments:
            subjects_by_section.setdefault(a.section_id, []).append(a.subject)
        for enrollment in enrolled_preview:
            enrollment.subject_labels = subjects_by_section.get(enrollment.section_id, [])
        context.update(
            subject_stats=subject_stats,
            enrolled_preview=enrolled_preview,
            faculty_chart_data_json=json.dumps({
                'subject_labels': [s['subject'].code for s in subject_stats],
                'subject_percentages': [s['percentage'] for s in subject_stats],
                'threshold': threshold,
                'by_date_labels': [row['date'].isoformat() for row in by_date],
                'by_date_attended': [row['attended_count'] for row in by_date],
                'by_date_absent': [row['absent_count'] for row in by_date],
            }),
        )

        active_qr = sessions.filter(
            method=AttendanceMethod.QR,
            status=AttendanceSession.Status.ONGOING,
            qr_expires_at__gt=timezone.now(),
        ).select_related(
            'class_assignment__subject', 'class_assignment__section'
        ).first()
        if active_qr is not None:
            context['active_qr_session'] = active_qr
            context['active_qr_image'] = make_qr_image_data_uri(
                qr_payload_url(request, active_qr)
            )
        form = start_form or StartAttendanceSessionForm(profile)
        context['start_form'] = form
        context['assignments_json'] = json.dumps(form.assignments_data)
    return context


@role_required(User.Role.FACULTY)
def faculty_dashboard(request):
    return render(
        request, 'dashboard/faculty.html', faculty_dashboard_context(request)
    )


@role_required(User.Role.HOD)
def hod_dashboard(request):
    """Department analytics (strictly own department; ADMIN sees global).

    All attendance percentages use finalized (COMPLETED) sessions and
    attended = PRESENT + LATE records, matching the student dashboard.
    """
    from attendance.models import AttendanceCorrectionRequest

    profile = _profile(request.user, 'hod_profile')
    if not profile and request.user.role != User.Role.ADMIN:
        # A HOD-role account without a configured department gets nothing.
        return render(request, '403.html', status=403)
    department = profile.department if profile else None
    threshold = float(getattr(settings, 'ATTENDANCE_SHORTAGE_PERCENTAGE', 75))

    dept_filter = {}
    if department is not None:
        dept_filter = {'class_assignment__subject__department': department}
    completed_sessions = list(
        AttendanceSession.objects.filter(
            status=AttendanceSession.Status.COMPLETED, **dept_filter
        ).select_related(
            'class_assignment__subject', 'class_assignment__section',
            'class_assignment__section__branch',
            'class_assignment__section__semester',
        )
    )
    records_by_session = {}
    if completed_sessions:
        for rec in AttendanceRecord.objects.filter(
            session__in=[s.pk for s in completed_sessions]
        ):
            records_by_session.setdefault(rec.session_id, []).append(rec)

    def grouped(key_fn, label_fn):
        groups = {}
        for sess in completed_sessions:
            key, label = key_fn(sess), label_fn(sess)
            entry = groups.setdefault(key, {
                'label': label, 'conducted': 0, 'attended': 0, 'absences': 0,
                'total_records': 0})
            entry['conducted'] += 1
            for rec in records_by_session.get(sess.pk, []):
                entry['total_records'] += 1
                if rec.status in (AttendanceRecord.Status.PRESENT,
                                  AttendanceRecord.Status.LATE):
                    entry['attended'] += 1
                elif rec.status == AttendanceRecord.Status.ABSENT:
                    entry['absences'] += 1
        result = []
        for entry in groups.values():
            pct = (round(100 * entry['attended'] / entry['total_records'], 1)
                   if entry['total_records'] else 0.0)
            entry.update(
                percentage=pct,
                bar_class=('bg-success' if pct >= threshold
                           else 'bg-warning' if pct >= 60 else 'bg-danger'),
            )
            result.append(entry)
        return sorted(result, key=lambda e: e['label'])

    branch_stats = grouped(
        lambda s: s.class_assignment.section.branch_id,
        lambda s: str(s.class_assignment.section.branch))
    semester_stats = grouped(
        lambda s: s.class_assignment.section.semester_id,
        lambda s: str(s.class_assignment.section.semester))
    # Subject rows keyed by subject, including zero-conducted dept subjects.
    subject_qs = (
        Subject.objects.filter(department=department)
        if department is not None else Subject.objects.all()
    )
    subject_stats = []
    subject_rows = {}
    for sess in completed_sessions:
        subject = sess.class_assignment.subject
        row = subject_rows.setdefault(subject.pk, {
            'subject': subject, 'conducted': 0, 'attended': 0, 'absences': 0,
            'total_records': 0})
        row['conducted'] += 1
        for rec in records_by_session.get(sess.pk, []):
            row['total_records'] += 1
            if rec.status in (AttendanceRecord.Status.PRESENT,
                              AttendanceRecord.Status.LATE):
                row['attended'] += 1
            elif rec.status == AttendanceRecord.Status.ABSENT:
                row['absences'] += 1
    for subject in subject_qs.order_by('code'):
        row = subject_rows.setdefault(subject.pk, {
            'subject': subject, 'conducted': 0, 'attended': 0, 'absences': 0,
            'total_records': 0})
        pct = (round(100 * row['attended'] / row['total_records'], 1)
               if row['total_records'] else 0.0)
        row.update(
            percentage=pct,
            bar_class=('bg-success' if pct >= threshold
                       else 'bg-warning' if pct >= 60 else 'bg-danger'),
        )
        subject_stats.append(row)

    # Students below threshold (finalized only, conducted > 0).
    students_qs = StudentProfile.objects.filter(is_active=True)
    if department is not None:
        students_qs = students_qs.filter(department=department)
    completed_by_enrollment_key = {}
    for sess in completed_sessions:
        key = (sess.class_assignment.section_id,
               sess.class_assignment.section.semester_id)
        completed_by_enrollment_key.setdefault(key, []).append(sess)
    below_threshold = []
    for student in students_qs.select_related('user', 'branch', 'current_semester'):
        keys = {(e.section_id, e.semester_id) for e in student.enrollments.all()}
        sessions = [s for key in keys
                    for s in completed_by_enrollment_key.get(key, [])]
        if not sessions:
            continue
        attended = sum(
            1 for sess in sessions
            for rec in records_by_session.get(sess.pk, [])
            if rec.student_id == student.pk
            and rec.status in (AttendanceRecord.Status.PRESENT,
                               AttendanceRecord.Status.LATE)
        )
        pct = round(100 * attended / len(sessions), 1) if sessions else 0.0
        if pct < threshold:
            below_threshold.append({
                'student': student, 'conducted': len(sessions),
                'attended': attended, 'missed': len(sessions) - attended,
                'percentage': pct,
            })
    below_threshold.sort(key=lambda e: e['percentage'])

    faculty_qs = FacultyProfile.objects.filter(is_active=True)
    if department is not None:
        faculty_qs = faculty_qs.filter(department=department)
    faculty_stats = list(
        faculty_qs.select_related('user', 'department')
        .annotate(
            assignment_count=Count('class_assignments', distinct=True),
            session_count=Count('conducted_sessions', distinct=True),
            finalized_count=Count(
                'conducted_sessions', distinct=True,
                filter=Q(conducted_sessions__status=AttendanceSession.Status.COMPLETED)),
        ).order_by('faculty_id')
    )

    corrections_qs = AttendanceCorrectionRequest.objects.select_related(
        'student', 'student__user', 'record', 'record__session',
        'record__session__class_assignment',
        'record__session__class_assignment__subject',
        'record__session__class_assignment__section',
    )
    if department is not None:
        corrections_qs = corrections_qs.filter(
            record__session__class_assignment__subject__department=department)
    pending_corrections = list(
        corrections_qs.filter(status=AttendanceCorrectionRequest.Status.PENDING)[:10]
    )

    total_attended = sum(s['attended'] for s in subject_stats)
    context = {
        'profile': profile,
        'department': department,
        'student_count': students_qs.count(),
        'faculty_count': faculty_qs.count(),
        'branch_count': (Branch.objects.filter(department=department).count()
                         if department else Branch.objects.count()),
        'section_count': (Section.objects.filter(branch__department=department).count()
                          if department else Section.objects.count()),
        'subject_count': subject_qs.count(),
        'assignment_count': ClassAssignment.objects.filter(
            subject__department=department).count() if department else ClassAssignment.objects.count(),
        'session_count': AttendanceSession.objects.filter(**dept_filter).count(),
        'finalized_conducted': len(completed_sessions),
        'overall_percentage': (
            round(100 * total_attended
                  / max(1, sum(s['total_records'] for s in subject_stats)), 1)
            if completed_sessions and sum(s['total_records'] for s in subject_stats) else 0.0
        ),
        'branch_stats': branch_stats,
        'semester_stats': semester_stats,
        'subject_stats': subject_stats,
        'below_threshold': below_threshold,
        'faculty_stats': faculty_stats,
        'pending_corrections': pending_corrections,
        'pending_count': corrections_qs.filter(
            status=AttendanceCorrectionRequest.Status.PENDING).count(),
        'shortage_threshold': threshold,
        'hod_chart_data_json': json.dumps({
            'branch_labels': [b['label'] for b in branch_stats],
            'branch_percentages': [b['percentage'] for b in branch_stats],
            'semester_labels': [s['label'] for s in semester_stats],
            'semester_percentages': [s['percentage'] for s in semester_stats],
            'subject_labels': [s['subject'].code for s in subject_stats],
            'subject_percentages': [s['percentage'] for s in subject_stats],
            'threshold': threshold,
        }),
    }
    return render(request, 'dashboard/hod.html', context)


@role_required(User.Role.ADMIN)
def admin_dashboard(request):
    role_counts = {
        row['role']: row['n'] for row in User.objects.values('role').annotate(n=Count('id'))
    }
    finalized_records = AttendanceRecord.objects.filter(
        session__status=AttendanceSession.Status.COMPLETED)
    status_counts = {
        row['status']: row['n'] for row in finalized_records.values('status').annotate(n=Count('id'))
    }
    present_like = (status_counts.get(AttendanceRecord.Status.PRESENT, 0)
                    + status_counts.get(AttendanceRecord.Status.LATE, 0))
    finalized_total = finalized_records.count()
    context = {
        'total_users': User.objects.count(),
        'student_users': role_counts.get(User.Role.STUDENT, 0),
        'faculty_users': role_counts.get(User.Role.FACULTY, 0),
        'hod_users': role_counts.get(User.Role.HOD, 0),
        'admin_users': role_counts.get(User.Role.ADMIN, 0),
        'department_count': Department.objects.count(),
        'subject_count': Subject.objects.count(),
        'student_count': StudentProfile.objects.count(),
        'faculty_count': FacultyProfile.objects.count(),
        'hod_count': HODProfile.objects.count(),
        'session_count': AttendanceSession.objects.count(),
        'finalized_session_count': AttendanceSession.objects.filter(
            status=AttendanceSession.Status.COMPLETED).count(),
        'ongoing_session_count': AttendanceSession.objects.filter(
            status=AttendanceSession.Status.ONGOING).count(),
        'record_count': AttendanceRecord.objects.count(),
        'present_count': status_counts.get(AttendanceRecord.Status.PRESENT, 0),
        'late_count': status_counts.get(AttendanceRecord.Status.LATE, 0),
        'absent_count': status_counts.get(AttendanceRecord.Status.ABSENT, 0),
        'excused_count': status_counts.get(AttendanceRecord.Status.EXCUSED, 0),
        'overall_percentage': (
            round(100 * present_like / finalized_total, 1) if finalized_total else 0.0
        ),
        'attendance_status_json': json.dumps({
            'labels': ['Present', 'Late', 'Absent', 'Excused'],
            'data': [
                status_counts.get(AttendanceRecord.Status.PRESENT, 0),
                status_counts.get(AttendanceRecord.Status.LATE, 0),
                status_counts.get(AttendanceRecord.Status.ABSENT, 0),
                status_counts.get(AttendanceRecord.Status.EXCUSED, 0),
            ],
        }),
        'recent_audit_logs': AuditLog.objects.select_related('actor')[:10],
    }
    return render(request, 'dashboard/admin.html', context)


@role_required(User.Role.ADMIN)
def admin_users(request):
    """All user accounts with search/filter/sort (ADMIN only)."""
    qs = User.objects.all()
    qs = qs.filter(icontains_q(request.GET.get('q', ''), [
        'username', 'first_name', 'last_name', 'email',
        'student_profile__usn', 'faculty_profile__faculty_id',
    ]))
    qs = apply_get_filters(qs, request, {
        'role': 'role',
        'status': ('is_active', 'bool'),
    })
    page_obj, context = sort_and_paginate(request, qs, {
        'username': 'username', 'name': 'first_name', 'email': 'email',
        'role': 'role', 'joined': 'date_joined', 'status': 'is_active',
    }, default_sort='username')
    context['role_choices'] = User.Role.choices
    return render(request, 'dashboard/admin_users.html', context)


@role_required(User.Role.ADMIN)
@require_POST
@transaction.atomic
def admin_user_toggle_active(request, pk):
    target = get_object_or_404(User, pk=pk)
    if target.pk == request.user.pk:
        messages.error(request, 'You cannot deactivate your own account.')
        return redirect(reverse('dashboard:admin_users'))
    target.is_active = not target.is_active
    target.save(update_fields=['is_active'])
    for attr in ('student_profile', 'faculty_profile', 'hod_profile'):
        profile = getattr(target, attr, None)
        if profile is not None:
            profile.is_active = target.is_active
            profile.save(update_fields=['is_active', 'updated_at'])
    AuditLog.objects.create(
        actor=request.user,
        action='user.activated' if target.is_active else 'user.deactivated',
        model_name='User', object_id=target.pk,
        description=f'User {target.username} {"activated" if target.is_active else "deactivated"}',
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(
        request,
        f'User {target.username} {"activated" if target.is_active else "deactivated"}.',
    )
    return redirect(reverse('dashboard:admin_users'))

