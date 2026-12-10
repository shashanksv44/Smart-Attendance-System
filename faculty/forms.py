import re
from datetime import datetime, timedelta

from django.conf import settings

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from academics.models import Branch, Department, Section, Semester, Subject
from attendance.models import AttendanceMethod, AttendanceSession
from attendance.services import generate_qr_token, new_qr_nonce, token_hash
from core.utils import style_form_fields

from .models import FacultyProfile, HODProfile
from .utils import FACULTY_ID_RE, generate_faculty_id

User = get_user_model()
PHONE_RE = re.compile(r'^[0-9+\-\s]{7,15}$')
USERNAME_RE = re.compile(r'^[\w.@+-]+$')


class _BaseAccountForm(forms.Form):
    """Common admin account fields for Faculty/HOD create + edit."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    phone = forms.CharField(max_length=15, required=False)
    password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Set on create; leave blank on edit to keep the current password.',
    )
    is_active = forms.BooleanField(required=False, initial=True)

    def __init__(self, *args, instance=None, **kwargs):
        self.instance = instance
        if instance is not None and not args and 'initial' not in kwargs:
            user = instance.user
            kwargs['initial'] = {
                'first_name': user.first_name,
                'last_name': user.last_name,
                'username': user.username,
                'email': user.email,
                'phone': user.phone,
                'is_active': instance.is_active and user.is_active,
            }
        super().__init__(*args, **kwargs)
        if instance is None:
            self.fields['password'].required = True
        style_form_fields(self)

    # -- cleaners ------------------------------------------------------------
    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        if not USERNAME_RE.match(username):
            raise ValidationError('Enter a valid username (letters, digits and @/./+/-/_ only).')
        qs = User.objects.filter(username__iexact=username)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.user_id)
        if qs.exists():
            raise ValidationError('This username is already taken.')
        return username

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        qs = User.objects.filter(email__iexact=email)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.user_id)
        if qs.exists():
            raise ValidationError('An account with this e-mail already exists.')
        return email

    def clean_phone(self):
        phone = self.cleaned_data['phone'].strip()
        if phone and not PHONE_RE.match(phone):
            raise ValidationError('Enter a valid phone number.')
        return phone

    def clean_password(self):
        password = self.cleaned_data.get('password', '')
        if password:
            candidate = User(
                username=self.cleaned_data.get('username', ''),
                email=self.cleaned_data.get('email', ''),
                first_name=self.cleaned_data.get('first_name', ''),
            )
            validate_password(password, user=candidate)
        return password

    def _apply_user_fields(self, user):
        data = self.cleaned_data
        user.first_name = data['first_name']
        user.last_name = data['last_name']
        user.username = data['username']
        user.email = data['email']
        user.phone = data['phone']
        user.is_active = data['is_active']
        if data.get('password'):
            user.set_password(data['password'])
        return user


class FacultyAccountForm(_BaseAccountForm):
    """Create/edit a FACULTY account (user + FacultyProfile, atomically)."""

    faculty_id = forms.CharField(
        required=False, max_length=20,
        help_text='Leave blank to auto-generate a unique Faculty ID.',
    )
    department = forms.ModelChoiceField(
        queryset=Department.objects.filter(is_active=True)
    )
    designation = forms.CharField(max_length=100, required=False)
    qualification = forms.CharField(max_length=150, required=False)
    profile_photo = forms.ImageField(required=False)
    date_of_joining = forms.DateField(
        required=False, widget=forms.DateInput(attrs={'type': 'date'})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance is not None:
            initial = self.fields['faculty_id']
            initial.initial = self.instance.faculty_id
            self.fields['department'].initial = self.instance.department_id
            self.fields['designation'].initial = self.instance.designation
            self.fields['qualification'].initial = self.instance.qualification
            self.fields['date_of_joining'].initial = self.instance.date_of_joining

    def clean_faculty_id(self):
        faculty_id = self.cleaned_data['faculty_id'].strip().upper()
        if faculty_id:
            if not FACULTY_ID_RE.match(faculty_id):
                raise ValidationError('Faculty ID must be 3-20 letters/digits/hyphens.')
            qs = FacultyProfile.objects.filter(faculty_id__iexact=faculty_id)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError('This Faculty ID is already in use.')
        return faculty_id

    @transaction.atomic
    def save(self, commit=True):
        data = self.cleaned_data
        manual_id = bool(data['faculty_id'])
        if self.instance is None:
            # Generated IDs can race under concurrency; DB unique constraint
            # guards us, and we regenerate + retry a few times.
            for _attempt in range(5):
                faculty_id = data['faculty_id'] or generate_faculty_id()
                try:
                    with transaction.atomic():
                        user = self._apply_user_fields(
                            User(username=data['username'], role=User.Role.FACULTY)
                        )
                        user.set_password(data['password'])
                        user.save()
                        profile = FacultyProfile.objects.create(
                            user=user, faculty_id=faculty_id,
                            department=data['department'],
                            designation=data['designation'],
                            qualification=data['qualification'],
                            date_of_joining=data['date_of_joining'],
                            is_active=data['is_active'],
                        )
                        if data.get('profile_photo'):
                            profile.profile_photo = data['profile_photo']
                            profile.save(update_fields=['profile_photo'])
                    return profile
                except IntegrityError:
                    if manual_id:
                        raise
            raise ValidationError('Could not generate a unique Faculty ID. Please retry.')
        profile = self.instance
        user = self._apply_user_fields(profile.user)
        user.save()
        profile.faculty_id = data['faculty_id'] or generate_faculty_id()
        profile.department = data['department']
        profile.designation = data['designation']
        profile.qualification = data['qualification']
        profile.date_of_joining = data['date_of_joining']
        profile.is_active = data['is_active']
        if isinstance(data.get('profile_photo'), bool):
            profile.profile_photo = '' if data['profile_photo'] is False else profile.profile_photo
        elif data.get('profile_photo'):
            profile.profile_photo = data['profile_photo']
        profile.save()
        return profile


class HODAccountForm(_BaseAccountForm):
    """Create/edit an HOD account (user + HODProfile, atomically)."""

    department = forms.ModelChoiceField(
        queryset=Department.objects.all()
    )
    appointed_date = forms.DateField(
        required=False, widget=forms.DateInput(attrs={'type': 'date'})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance is not None:
            self.fields['department'].initial = self.instance.department_id
            self.fields['appointed_date'].initial = self.instance.appointed_date

    def clean_department(self):
        department = self.cleaned_data['department']
        qs = HODProfile.objects.filter(department=department)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ValidationError('This department already has an HOD.')
        return department

    @transaction.atomic
    def save(self):
        data = self.cleaned_data
        if self.instance is None:
            user = self._apply_user_fields(
                User(username=data['username'], role=User.Role.HOD)
            )
            user.set_password(data['password'])
            user.save()
            return HODProfile.objects.create(
                user=user, department=data['department'],
                appointed_date=data['appointed_date'],
                is_active=data['is_active'],
            )
        profile = self.instance
        user = self._apply_user_fields(profile.user)
        user.save()
        profile.department = data['department']
        profile.appointed_date = data['appointed_date']
        profile.is_active = data['is_active']
        profile.save()
        # Keep a linked faculty profile (teaching HOD) in the same department.
        faculty_profile = getattr(user, 'faculty_profile', None)
        if faculty_profile and faculty_profile.department_id != data['department'].pk:
            faculty_profile.department = data['department']
            faculty_profile.save(update_fields=['department'])
        return profile


class StartAttendanceSessionForm(forms.Form):
    """Start a manual attendance session for one of *my* class assignments.

    Subject/Branch/Semester/Section are cascaded in the browser, but the
    server re-derives the assignment from the combination and rejects
    anything the faculty member is not actually assigned to teach.
    """

    # Selection order: Branch -> Semester -> Section -> Subject.
    branch = forms.ModelChoiceField(
        queryset=Branch.objects.none(), empty_label='Select branch')
    semester = forms.ModelChoiceField(
        queryset=Semester.objects.none(), empty_label='Select semester')
    section = forms.ModelChoiceField(
        queryset=Section.objects.none(), empty_label='Select section')
    subject = forms.ModelChoiceField(
        queryset=Subject.objects.none(), empty_label='Select subject')
    date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={'type': 'time'}))
    room = forms.CharField(required=False, max_length=50)
    topic = forms.CharField(required=False, max_length=200)
    method = forms.ChoiceField(
        choices=[
            (AttendanceMethod.MANUAL, 'Manual'),
            (AttendanceMethod.QR, 'QR Code'),
        ],
        initial=AttendanceMethod.MANUAL,
        help_text='QR sessions generate an expiring code students scan to mark themselves present.',
    )
    qr_expiry_minutes = forms.ChoiceField(
        required=False,
        choices=[('5', '5 minutes'), ('10', '10 minutes'),
                 ('15', '15 minutes'), ('30', '30 minutes')],
        initial=str(getattr(settings, 'QR_TOKEN_TTL_MINUTES', 10)),
        label='QR expiry',
        help_text='Only used when the method is QR Code.',
    )

    def __init__(self, faculty_profile, *args, **kwargs):
        self.faculty_profile = faculty_profile
        assignments = faculty_profile.class_assignments.filter(is_active=True)
        if not args and 'initial' not in kwargs:
            now = timezone.localtime()
            kwargs['initial'] = {'date': now.date(), 'start_time': now.time()}
        super().__init__(*args, **kwargs)
        self.fields['subject'].queryset = Subject.objects.filter(
            pk__in=assignments.values('subject_id')).distinct().order_by('code')
        self.fields['branch'].queryset = Branch.objects.filter(
            pk__in=assignments.values('section__branch_id')).distinct().order_by('code')
        self.fields['semester'].queryset = Semester.objects.filter(
            pk__in=assignments.values('section__semester_id')).distinct()
        self.fields['section'].queryset = Section.objects.filter(
            pk__in=assignments.values('section_id')).distinct().order_by('branch__code', 'name')
        style_form_fields(self)
        self.assignment = None

    def clean(self):
        cleaned = super().clean()
        subject, branch = cleaned.get('subject'), cleaned.get('branch')
        semester, section = cleaned.get('semester'), cleaned.get('section')
        if not all([subject, branch, semester, section]):
            return cleaned
        assignment = (
            self.faculty_profile.class_assignments
            .filter(is_active=True, subject=subject, section=section)
            .select_related('section', 'section__branch', 'section__semester')
            .first()
        )
        if assignment is None:
            self.add_error(
                None,
                'You are not assigned to teach this subject for this section. '
                'Choose one of your assigned classes.',
            )
            return cleaned
        if section.branch_id != branch.pk:
            self.add_error('branch', 'Branch does not match the selected section.')
            return cleaned
        if section.semester_id != semester.pk:
            self.add_error('semester', 'Semester does not match the selected section.')
            return cleaned
        self.assignment = assignment

        if AttendanceSession.objects.filter(
            class_assignment=assignment, status=AttendanceSession.Status.ONGOING
        ).exists():
            self.add_error(
                None, 'An ongoing session already exists for this class. Close it first.')
            return cleaned
        if AttendanceSession.objects.filter(
            class_assignment=assignment,
            date=cleaned.get('date'), start_time=cleaned.get('start_time'),
        ).exists():
            self.add_error(
                None, 'A session already exists for this class at that date and time.')
        return cleaned

    @property
    def assignments_data(self):
        """JSON-serialisable assignment list driving the cascading selects."""
        return [
            {
                'subject_id': a.subject_id,
                'branch_id': a.section.branch_id,
                'semester_id': a.section.semester_id,
                'section_id': a.section_id,
                'subject_label': str(a.subject),
                'branch_label': str(a.section.branch),
                'semester_label': str(a.section.semester),
                'section_label': str(a.section),
            }
            for a in self.faculty_profile.class_assignments.filter(is_active=True)
            .select_related('subject', 'section__branch', 'section__semester')
        ]

    def save(self):
        data = self.cleaned_data
        start_dt = datetime.combine(data['date'], data['start_time'])
        now_local = timezone.localtime().replace(tzinfo=None)
        status = (
            AttendanceSession.Status.ONGOING if start_dt <= now_local
            else AttendanceSession.Status.SCHEDULED
        )
        method = data['method']
        qr_kwargs = {}
        if method == AttendanceMethod.QR:
            ttl = int(data.get('qr_expiry_minutes')
                      or getattr(settings, 'QR_TOKEN_TTL_MINUTES', 10))
            start_aware = timezone.make_aware(start_dt).replace(microsecond=0)
            qr_kwargs = {
                'qr_nonce': new_qr_nonce(),
                'qr_expires_at': start_aware + timedelta(minutes=ttl),
            }
        with transaction.atomic():
            session = AttendanceSession.objects.create(
                class_assignment=self.assignment,
                conducted_by=self.faculty_profile,
                date=data['date'],
                start_time=data['start_time'],
                room=data.get('room', ''),
                topic=data.get('topic', ''),
                method=method,
                status=status,
                **qr_kwargs,
            )
            if method == AttendanceMethod.QR:
                session.qr_token_hash = token_hash(generate_qr_token(session))
                session.save(update_fields=['qr_token_hash'])
        return session
