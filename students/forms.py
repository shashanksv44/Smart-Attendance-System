import re

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from academics.models import Branch, Section, Semester

from .face import inspect_face_samples
from .models import StudentEnrollment, StudentFaceSample, StudentProfile

User = get_user_model()

USN_RE = re.compile(r'^[A-Z0-9][A-Z0-9-]{2,19}$')
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'-]*$")

WIDGET_CLASS = 'form-control'


class StudentRegistrationForm(forms.Form):
    """Student self-registration with live face enrolment.

    Username is the USN; e-mail must also be unique. Section must belong
    to the chosen branch *and* semester (checked again server-side even
    though the UI cascades the choices). Face samples are the JSON list
    produced by the webcam capture — there is no photo upload field.
    """

    full_name = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={
            'class': WIDGET_CLASS, 'placeholder': 'e.g. Asha Rao',
            'autocomplete': 'name',
        }),
    )
    usn = forms.CharField(
        max_length=20,
        widget=forms.TextInput(attrs={
            'class': WIDGET_CLASS, 'placeholder': 'e.g. 1NT24CS001',
            'autocomplete': 'off', 'style': 'text-transform: uppercase',
        }),
    )
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': WIDGET_CLASS, 'placeholder': 'you@example.com',
            'autocomplete': 'email',
        })
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': WIDGET_CLASS, 'autocomplete': 'new-password',
            'placeholder': 'Strong password',
        })
    )
    branch = forms.ModelChoiceField(
        queryset=Branch.objects.filter(is_active=True).select_related('department'),
        empty_label='Select branch',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    semester = forms.ModelChoiceField(
        queryset=Semester.objects.filter(is_active=True),
        empty_label='Select semester',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    section = forms.ModelChoiceField(
        queryset=Section.objects.filter(is_active=True).select_related('branch', 'semester'),
        empty_label='Select section',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    consent = forms.BooleanField(
        required=True,
        label=(
            'I consent to SmartAttend capturing and securely storing '
            'multiple live webcam images of my face for attendance verification.'
        ),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    # Populated by the webcam capture script (JSON data URLs). Hidden on
    # purpose: ordinary file uploads are never accepted here.
    face_samples = forms.CharField(
        required=False, max_length=5_000_000,
        widget=forms.HiddenInput(),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.face_images = []
        self.fields['branch'].label = 'Branch'
        self.fields['semester'].label = 'Semester'
        self.fields['section'].label = 'Section'

    # -- field cleaners ----------------------------------------------------
    def clean_full_name(self):
        name = self.cleaned_data['full_name'].strip()
        if not NAME_RE.match(name):
            raise ValidationError('Enter a valid name (letters, spaces, dots only).')
        # Single names are allowed (last name stays blank) — many
        # students register with one name only.
        return ' '.join(name.split())

    def clean_usn(self):
        usn = self.cleaned_data['usn'].strip().upper()
        if not USN_RE.match(usn):
            raise ValidationError(
                'USN must be 3-20 characters: letters, digits or hyphens.'
            )
        if StudentProfile.objects.filter(usn__iexact=usn).exists():
            raise ValidationError('A student with this USN is already registered.')
        if User.objects.filter(username__iexact=usn).exists():
            raise ValidationError('A student with this USN is already registered.')
        return usn

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError('An account with this e-mail already exists.')
        return email

    def clean_password(self):
        password = self.cleaned_data['password']
        candidate = User(
            username=self.cleaned_data.get('usn', ''),
            email=self.cleaned_data.get('email', ''),
            first_name=self.cleaned_data.get('full_name', '').split()[0]
            if self.cleaned_data.get('full_name') else '',
        )
        validate_password(password, user=candidate)
        return password

    def clean_face_samples(self):
        raw = self.cleaned_data.get('face_samples', '')
        self.face_images = inspect_face_samples(raw)
        return raw

    # -- cross-field validation ---------------------------------------------
    def clean(self):
        cleaned = super().clean()
        branch, semester, section = (
            cleaned.get('branch'), cleaned.get('semester'), cleaned.get('section')
        )
        if branch and section and section.branch_id != branch.pk:
            self.add_error('section', 'Section does not belong to the selected branch.')
        if semester and section and section.semester_id != semester.pk:
            self.add_error('section', 'Section does not belong to the selected semester.')
        if section and semester:
            enrolled = StudentEnrollment.objects.filter(
                section=section, semester=semester, is_active=True
            ).count()
            if enrolled >= section.capacity:
                self.add_error('section', 'This section has reached its capacity.')
        return cleaned

    # -- persistence ---------------------------------------------------------
    @transaction.atomic
    def save(self):
        data = self.cleaned_data
        parts = data['full_name'].split()
        user = User.objects.create_user(
            username=data['usn'],
            email=data['email'],
            password=data['password'],
            first_name=parts[0][:150],
            last_name=' '.join(parts[1:])[:150],
            role=User.Role.STUDENT,
        )
        branch = data['branch']
        profile = StudentProfile.objects.create(
            user=user,
            usn=data['usn'],
            department=branch.department,
            branch=branch,
            current_semester=data['semester'],
        )
        StudentEnrollment.objects.create(
            student=profile, section=data['section'], semester=data['semester']
        )
        StudentFaceSample.objects.bulk_create([
            StudentFaceSample(
                student=profile,
                image_data=sample['data'],
                image_hash=sample['hash'],
                width=sample['width'],
                height=sample['height'],
                consent_given=True,
            )
            for sample in self.face_images
        ])
        return profile


class StudentEnrollmentForm(forms.ModelForm):
    """Admin assignment of a student to a class (section + semester).

    Cross-field rules (section/semester, section branch ↔ student
    branch, one enrollment per student per semester) are enforced by
    StudentEnrollment.clean() and its unique constraint.
    """

    class Meta:
        model = StudentEnrollment
        fields = ['student', 'section', 'semester', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['student'].queryset = StudentProfile.objects.all().select_related(
            'user', 'department', 'branch'
        )
        self.fields['section'].queryset = Section.objects.filter(
            is_active=True
        ).select_related('branch', 'semester')
        self.fields['semester'].queryset = Semester.objects.filter(is_active=True)
        from core.utils import style_form_fields
        style_form_fields(self)


class StudentProfileEditForm(forms.Form):
    """Own-profile management (USN/department/branch are read-only:
    they are identity/academic-placement fields managed by the office,
    not self-service edits)."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField()
    phone = forms.CharField(max_length=15, required=False)
    gender = forms.ChoiceField(
        choices=[('', 'Prefer not to say')] + list(StudentProfile.Gender.choices),
        required=False,
    )
    date_of_birth = forms.DateField(
        required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    address = forms.CharField(
        required=False, widget=forms.Textarea(attrs={'rows': 3}))
    admission_year = forms.IntegerField(required=False)
    profile_photo = forms.ImageField(required=False)

    def __init__(self, *args, profile=None, **kwargs):
        self.profile = profile
        if profile is not None and not args and 'initial' not in kwargs:
            user = profile.user
            kwargs['initial'] = {
                'first_name': user.first_name,
                'last_name': user.last_name,
                'email': user.email,
                'phone': profile.phone,
                'gender': profile.gender,
                'date_of_birth': profile.date_of_birth,
                'address': profile.address,
                'admission_year': profile.admission_year,
                'profile_photo': profile.profile_photo,
            }
        super().__init__(*args, **kwargs)
        from core.utils import style_form_fields
        style_form_fields(self)

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        qs = User.objects.filter(email__iexact=email)
        if self.profile is not None:
            qs = qs.exclude(pk=self.profile.user_id)
        if qs.exists():
            raise ValidationError('An account with this e-mail already exists.')
        return email

    @transaction.atomic
    def save(self):
        data = self.cleaned_data
        user = self.profile.user
        user.first_name = data['first_name']
        user.last_name = data['last_name']
        user.email = data['email']
        user.save(update_fields=['first_name', 'last_name', 'email'])
        profile = self.profile
        profile.phone = data['phone']
        profile.gender = data['gender']
        profile.date_of_birth = data['date_of_birth']
        profile.address = data['address']
        profile.admission_year = data['admission_year']
        photo = data.get('profile_photo')
        if isinstance(photo, bool):  # ClearableFileInput "clear" checkbox
            if photo is False:
                profile.profile_photo = ''
        elif photo:
            profile.profile_photo = photo
        profile.save()
        return profile
