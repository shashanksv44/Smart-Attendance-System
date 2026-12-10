from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class FacultyProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='faculty_profile',
    )
    faculty_id = models.CharField(
        max_length=20, unique=True, help_text='Unique Faculty ID, e.g. FAC001'
    )
    department = models.ForeignKey(
        'academics.Department', on_delete=models.PROTECT,
        related_name='faculty_profiles',
    )
    designation = models.CharField(max_length=100, blank=True)
    qualification = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=15, blank=True)
    profile_photo = models.ImageField(
        upload_to='faculty/photos/', blank=True
    )
    date_of_joining = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['faculty_id']

    def clean(self):
        super().clean()
        if self.user_id and self.user.role not in (
            self.user.Role.FACULTY, self.user.Role.HOD
        ):
            raise ValidationError({
                'user': 'FacultyProfile must belong to a FACULTY or HOD user.'
            })

    def __str__(self):
        return f'{self.faculty_id} - {self.user.get_full_name() or self.user.username}'


class HODProfile(models.Model):
    """Head of Department — exactly one per department (OneToOne)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='hod_profile',
    )
    department = models.OneToOneField(
        'academics.Department', on_delete=models.CASCADE,
        related_name='hod_profile',
    )
    appointed_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['department__code']

    def clean(self):
        super().clean()
        errors = {}
        if self.user_id and self.user.role != self.user.Role.HOD:
            errors['user'] = 'HODProfile must belong to a user with role HOD.'
        if self.user_id and self.department_id:
            faculty_profile = getattr(self.user, 'faculty_profile', None)
            if faculty_profile and faculty_profile.department_id != self.department_id:
                errors['department'] = (
                    'HOD department must match the faculty profile department.'
                )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'HOD ({self.department.code}) - {self.user.username}'
