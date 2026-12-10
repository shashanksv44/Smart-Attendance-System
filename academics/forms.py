import re

from django import forms
from django.core.exceptions import ValidationError

from core.utils import style_form_fields

from .models import (
    Branch,
    ClassAssignment,
    Department,
    Section,
    Semester,
    Subject,
)

CODE_RE = re.compile(r'^[A-Z0-9][A-Z0-9\-]{0,19}$')
ACADEMIC_YEAR_RE = re.compile(r'^\d{4}-(?:\d{2}|\d{4})$')


class _StyledModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_form_fields(self)


class DepartmentForm(_StyledModelForm):
    class Meta:
        model = Department
        fields = ['name', 'code', 'description', 'is_active']

    def clean_code(self):
        code = self.cleaned_data['code'].strip().upper()
        if not CODE_RE.match(code):
            raise ValidationError('Code must be letters/digits/hyphens.')
        return code


class BranchForm(_StyledModelForm):
    class Meta:
        model = Branch
        fields = ['department', 'name', 'code', 'is_active']
        widgets = {'department': forms.Select()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['department'].queryset = Department.objects.all()

    def clean_code(self):
        code = self.cleaned_data['code'].strip().upper()
        if not CODE_RE.match(code):
            raise ValidationError('Code must be letters/digits/hyphens.')
        return code


class SemesterForm(_StyledModelForm):
    class Meta:
        model = Semester
        fields = ['semester_number', 'academic_year', 'is_active']
        widgets = {
            'semester_number': forms.Select(
                choices=[(i, f'Semester {i}') for i in range(1, 9)]
            ),
        }

    def clean_academic_year(self):
        year = self.cleaned_data['academic_year'].strip()
        if not ACADEMIC_YEAR_RE.match(year):
            raise ValidationError('Academic year must look like 2026-27 or 2026-2027.')
        return year


class SectionForm(_StyledModelForm):
    class Meta:
        model = Section
        fields = ['branch', 'semester', 'name', 'capacity', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['branch'].queryset = Branch.objects.all()
        self.fields['semester'].queryset = Semester.objects.all()


class SubjectForm(_StyledModelForm):
    class Meta:
        model = Subject
        fields = [
            'code', 'name', 'department', 'semester_number', 'credits', 'is_active'
        ]
        widgets = {
            'semester_number': forms.Select(
                choices=[(i, f'Semester {i}') for i in range(1, 9)]
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['department'].queryset = Department.objects.all()

    def clean_code(self):
        code = self.cleaned_data['code'].strip().upper()
        if not CODE_RE.match(code):
            raise ValidationError('Subject code must be letters/digits/hyphens.')
        return code


class ClassAssignmentForm(_StyledModelForm):
    class Meta:
        model = ClassAssignment
        fields = ['faculty', 'subject', 'section', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from faculty.models import FacultyProfile

        self.fields['faculty'].queryset = FacultyProfile.objects.filter(
            is_active=True
        ).select_related('user', 'department')
        self.fields['subject'].queryset = Subject.objects.filter(is_active=True)
        self.fields['section'].queryset = Section.objects.filter(is_active=True)
