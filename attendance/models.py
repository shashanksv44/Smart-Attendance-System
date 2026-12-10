from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class AttendanceMethod(models.TextChoices):
    MANUAL = 'MANUAL', 'Manual'
    QR = 'QR', 'QR Code'
    FACE = 'FACE', 'Face Recognition'
    GEOLOCATION = 'GEOLOCATION', 'Geolocation'


class AttendanceSession(models.Model):
    """One teaching session of a class assignment."""

    class Status(models.TextChoices):
        SCHEDULED = 'SCHEDULED', 'Scheduled'
        ONGOING = 'ONGOING', 'Ongoing'
        COMPLETED = 'COMPLETED', 'Completed'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class_assignment = models.ForeignKey(
        'academics.ClassAssignment', on_delete=models.CASCADE,
        related_name='attendance_sessions',
    )
    conducted_by = models.ForeignKey(
        'faculty.FacultyProfile', on_delete=models.PROTECT,
        related_name='conducted_sessions',
    )
    date = models.DateField(db_index=True)
    start_time = models.TimeField()
    end_time = models.TimeField(null=True, blank=True)
    room = models.CharField(max_length=50, blank=True)
    topic = models.CharField(max_length=200, blank=True)
    method = models.CharField(
        max_length=20, choices=AttendanceMethod.choices,
        default=AttendanceMethod.MANUAL,
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.SCHEDULED,
        db_index=True,
    )
    # QR attendance (method=QR only). The raw token is never stored: the
    # DB holds a random nonce, the SHA-256 hash of the signed token, and
    # its expiry. The usable signed token is rebuilt from these fields
    # for display, and cannot be forged without SECRET_KEY.
    qr_nonce = models.CharField(max_length=64, blank=True, default='')
    qr_token_hash = models.CharField(
        max_length=64, unique=True, null=True, blank=True, db_index=True
    )
    qr_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-start_time']
        constraints = [
            models.UniqueConstraint(
                fields=['class_assignment', 'date', 'start_time'],
                name='uniq_session_per_assignment_datetime',
            ),
            models.CheckConstraint(
                check=(
                    models.Q(end_time__isnull=True)
                    | models.Q(end_time__gt=models.F('start_time'))
                ),
                name='chk_session_end_after_start',
            ),
            models.CheckConstraint(
                check=(
                    models.Q(method__exact='MANUAL')
                    | (
                        models.Q(qr_nonce__gt='')
                        & models.Q(qr_expires_at__isnull=False)
                    )
                ),
                name='chk_qr_session_fields',
            ),
        ]

    @property
    def is_qr_session(self):
        return bool(self.qr_nonce and self.qr_token_hash and self.qr_expires_at)

    def qr_is_expired(self, now=None):
        from django.utils import timezone

        return bool(
            self.qr_expires_at and self.qr_expires_at <= (now or timezone.now())
        )

    def clean(self):
        super().clean()
        errors = {}
        if self.class_assignment_id and self.conducted_by_id:
            if self.conducted_by_id != self.class_assignment.faculty_id:
                errors['conducted_by'] = (
                    'Session must be conducted by the assigned faculty member.'
                )
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            errors['end_time'] = 'End time must be after start time.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.class_assignment} on {self.date} {self.start_time}'


class AttendanceRecord(models.Model):
    """One student's attendance in one session.

    The (session, student) unique constraint prevents duplicate records.
    """

    class Status(models.TextChoices):
        PRESENT = 'PRESENT', 'Present'
        ABSENT = 'ABSENT', 'Absent'
        LATE = 'LATE', 'Late'
        EXCUSED = 'EXCUSED', 'Excused'

    session = models.ForeignKey(
        AttendanceSession, on_delete=models.CASCADE, related_name='records'
    )
    student = models.ForeignKey(
        'students.StudentProfile', on_delete=models.CASCADE,
        related_name='attendance_records',
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ABSENT,
        db_index=True,
    )
    method = models.CharField(
        max_length=20, choices=AttendanceMethod.choices,
        default=AttendanceMethod.MANUAL,
    )
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='marked_attendance_records',
    )
    # Reserved for the future face-verification scoring (nullable, unused yet).
    face_confidence = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    marked_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['session', 'student__usn']
        constraints = [
            models.UniqueConstraint(
                fields=['session', 'student'],
                name='uniq_attendance_per_student_per_session',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.session_id and self.student_id:
            assignment = self.session.class_assignment
            enrolled = assignment.section.student_enrollments.filter(
                student_id=self.student_id,
                semester_id=assignment.section.semester_id,
                is_active=True,
            ).exists()
            if not enrolled:
                errors['student'] = (
                    'Student is not enrolled in this class section/semester.'
                )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.student.usn} - {self.get_status_display()} ({self.session.date})'


class AttendanceCorrectionRequest(models.Model):
    """A student's request to correct an ABSENT finalised record.

    Reviewed by the HOD of the session's department. Only one PENDING
    request per record is allowed (partial unique constraint); approval
    updates the linked record in the same transaction as the review.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'

    record = models.ForeignKey(
        AttendanceRecord, on_delete=models.CASCADE,
        related_name='correction_requests',
    )
    student = models.ForeignKey(
        'students.StudentProfile', on_delete=models.CASCADE,
        related_name='correction_requests',
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='attendance_correction_requests',
    )
    requested_status = models.CharField(
        max_length=20,
        choices=[
            (AttendanceRecord.Status.PRESENT, 'Present'),
            (AttendanceRecord.Status.LATE, 'Late'),
            (AttendanceRecord.Status.EXCUSED, 'Excused'),
        ],
    )
    reason = models.TextField()
    status = models.CharField(
        max_length=20, choices=Status.choices,
        default=Status.PENDING, db_index=True,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='reviewed_correction_requests',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['record'], condition=models.Q(status='PENDING'),
                name='uniq_pending_correction_per_record',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.record_id and self.student_id and self.record.student_id != self.student_id:
            errors['student'] = 'Student must match the attendance record.'
        if self.record_id and self.record.status != AttendanceRecord.Status.ABSENT:
            # Historical records may have been corrected already; only
            # ABSENT records are correctable at request time.
            if self.status == self.Status.PENDING and not self.pk:
                errors['record'] = 'Only absent records can be corrected.'
        if errors:
            raise ValidationError(errors)

    @property
    def department(self):
        return self.record.session.class_assignment.subject.department

    def __str__(self):
        return f'Correction {self.pk} ({self.status}) for {self.student.usn}'
