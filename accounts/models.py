from django.contrib.auth.models import AbstractUser
from django.db import models

from .managers import UserManager


class User(AbstractUser):
    """SmartAttend user with a campus role.

    Role-specific data lives in profile models:
    - STUDENT -> students.StudentProfile (unique USN)
    - FACULTY -> faculty.FacultyProfile (unique faculty_id)
    - HOD     -> faculty.HODProfile (one per department)
    - ADMIN   -> administrators; profile not required
    """

    class Role(models.TextChoices):
        STUDENT = 'STUDENT', 'Student'
        FACULTY = 'FACULTY', 'Faculty'
        HOD = 'HOD', 'HOD'
        ADMIN = 'ADMIN', 'Admin'

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.STUDENT,
        db_index=True,
    )
    phone = models.CharField(max_length=15, blank=True)

    objects = UserManager()

    class Meta:
        ordering = ['username']

    def __str__(self):
        return f'{self.username} ({self.get_role_display()})'

    @property
    def is_student(self):
        return self.role == self.Role.STUDENT

    @property
    def is_faculty(self):
        return self.role == self.Role.FACULTY

    @property
    def is_hod(self):
        return self.role == self.Role.HOD

    @property
    def is_admin_role(self):
        return self.role == self.Role.ADMIN
