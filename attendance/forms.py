from django import forms

from core.utils import style_form_fields

from .models import AttendanceRecord


class AttendanceCorrectionForm(forms.Form):
    """Student request to correct an ABSENT finalized record."""

    requested_status = forms.ChoiceField(
        choices=[
            (AttendanceRecord.Status.PRESENT, 'I was present'),
            (AttendanceRecord.Status.LATE, 'I was late'),
            (AttendanceRecord.Status.EXCUSED, 'Excused absence'),
        ],
        label='Requested status',
    )
    reason = forms.CharField(
        min_length=10,
        widget=forms.Textarea(attrs={'rows': 4}),
        help_text='Briefly explain why this record should be corrected (min. 10 characters).',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_form_fields(self)
