from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class StudentProfile(models.Model):
    class Gender(models.TextChoices):
        MALE = 'MALE', 'Male'
        FEMALE = 'FEMALE', 'Female'
        OTHER = 'OTHER', 'Other'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='student_profile',
    )
    usn = models.CharField(
        max_length=20, unique=True, help_text='University Seat Number, e.g. 1NT21CS001'
    )
    department = models.ForeignKey(
        'academics.Department', on_delete=models.PROTECT,
        related_name='student_profiles',
    )
    branch = models.ForeignKey(
        'academics.Branch', on_delete=models.PROTECT,
        related_name='student_profiles',
    )
    # Current placement for convenience; enrollment history is authoritative.
    current_semester = models.ForeignKey(
        'academics.Semester', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='student_profiles',
    )
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(
        max_length=10, choices=Gender.choices, blank=True
    )
    phone = models.CharField(max_length=15, blank=True)
    profile_photo = models.ImageField(
        upload_to='students/photos/', blank=True
    )
    address = models.TextField(blank=True)
    admission_year = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['usn']

    def clean(self):
        super().clean()
        errors = {}
        if self.user_id and self.user.role != self.user.Role.STUDENT:
            errors['user'] = 'StudentProfile must belong to a user with role STUDENT.'
        if self.branch_id and self.department_id:
            if self.branch.department_id != self.department_id:
                errors['branch'] = 'Branch must belong to the selected department.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.usn} - {self.user.get_full_name() or self.user.username}'


class StudentEnrollment(models.Model):
    """A student's placement in one section for one academic term."""

    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name='enrollments'
    )
    section = models.ForeignKey(
        'academics.Section', on_delete=models.CASCADE,
        related_name='student_enrollments',
    )
    semester = models.ForeignKey(
        'academics.Semester', on_delete=models.CASCADE,
        related_name='student_enrollments',
    )
    is_active = models.BooleanField(default=True)
    enrolled_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['semester', 'student__usn']
        constraints = [
            models.UniqueConstraint(
                fields=['student', 'semester'],
                name='uniq_student_enrollment_per_semester',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.section_id and self.semester_id:
            if self.section.semester_id != self.semester_id:
                errors['section'] = 'Section must belong to the enrollment semester.'
        if self.student_id and self.section_id:
            if self.student.branch_id != self.section.branch_id:
                errors['section'] = 'Section branch must match the student branch.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.student.usn} -> {self.section}'


class StudentFaceSample(models.Model):
    """A single live-webcam face sample captured at registration.

    Face images are biometric data: they are stored as BLOBs in the
    database — deliberately NOT under MEDIA_ROOT — so they are never
    reachable through a guessed /media/ URL. Access is only through
    authenticated server-side code (registration/attendance modules).
    ``image_hash`` is unique so the same frame cannot be re-registered
    for the same or another student.
    """

    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name='face_samples'
    )
    image_data = models.BinaryField(help_text='JPEG bytes from the live webcam capture')
    image_hash = models.CharField(max_length=64, unique=True, db_index=True)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    consent_given = models.BooleanField(default=False)
    captured_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['captured_at']

    def __str__(self):
        return f'Face sample {self.pk} for {self.student.usn}'
