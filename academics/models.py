from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Department(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, unique=True, help_text='e.g. CSE')
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.code} - {self.name}'


class Branch(models.Model):
    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, related_name='branches'
    )
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, help_text='e.g. CSE-A')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['department__code', 'code']
        constraints = [
            models.UniqueConstraint(
                fields=['department', 'code'], name='uniq_branch_code_per_department'
            ),
            models.UniqueConstraint(
                fields=['department', 'name'], name='uniq_branch_name_per_department'
            ),
        ]

    def __str__(self):
        return f'{self.code} ({self.department.code})'


class Semester(models.Model):
    """An academic term instance, e.g. semester 3 of 2025-26."""

    semester_number = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(8)]
    )
    academic_year = models.CharField(
        max_length=20, help_text='e.g. 2025-26'
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['academic_year', 'semester_number']
        constraints = [
            models.UniqueConstraint(
                fields=['academic_year', 'semester_number'],
                name='uniq_semester_per_academic_year',
            ),
            models.CheckConstraint(
                check=models.Q(semester_number__gte=1, semester_number__lte=8),
                name='chk_semester_number_1_8',
            ),
        ]

    def __str__(self):
        return f'Semester {self.semester_number} ({self.academic_year})'


class Section(models.Model):
    branch = models.ForeignKey(
        Branch, on_delete=models.CASCADE, related_name='sections'
    )
    semester = models.ForeignKey(
        Semester, on_delete=models.CASCADE, related_name='sections'
    )
    name = models.CharField(max_length=20, help_text='e.g. A, B')
    capacity = models.PositiveIntegerField(default=60)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['branch__code', 'semester__academic_year', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['branch', 'semester', 'name'],
                name='uniq_section_per_branch_semester',
            ),
            models.CheckConstraint(
                check=models.Q(capacity__gt=0), name='chk_section_capacity_positive'
            ),
        ]

    @property
    def department(self):
        return self.branch.department

    def __str__(self):
        return f'{self.branch.code}-{self.name} ({self.semester})'


class Subject(models.Model):
    code = models.CharField(max_length=20, unique=True, help_text='e.g. CS301')
    name = models.CharField(max_length=150)
    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, related_name='subjects'
    )
    # Curriculum semester (1-8), independent of a specific academic term.
    semester_number = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(8)]
    )
    credits = models.PositiveSmallIntegerField(default=3)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['semester_number', 'code']
        constraints = [
            models.CheckConstraint(
                check=models.Q(semester_number__gte=1, semester_number__lte=8),
                name='chk_subject_semester_number_1_8',
            ),
            models.CheckConstraint(
                check=models.Q(credits__gt=0), name='chk_subject_credits_positive'
            ),
        ]

    def __str__(self):
        return f'{self.code} - {self.name}'


class ClassAssignment(models.Model):
    """One faculty member teaches one subject to one section."""

    faculty = models.ForeignKey(
        'faculty.FacultyProfile', on_delete=models.CASCADE,
        related_name='class_assignments',
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name='class_assignments'
    )
    section = models.ForeignKey(
        Section, on_delete=models.CASCADE, related_name='class_assignments'
    )
    is_active = models.BooleanField(default=True)
    assigned_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['section', 'subject__code']
        constraints = [
            models.UniqueConstraint(
                fields=['subject', 'section'],
                name='uniq_subject_section_assignment',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.subject_id and self.section_id:
            if self.subject.department_id != self.section.branch.department_id:
                errors['subject'] = 'Subject department must match the section department.'
            if self.subject.semester_number != self.section.semester.semester_number:
                errors['subject'] = (
                    'Subject semester must match the section semester.'
                )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.subject.code} -> {self.section} ({self.faculty})'
