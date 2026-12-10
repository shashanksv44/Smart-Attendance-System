import re

from django.utils import timezone

from .models import FacultyProfile

FACULTY_ID_RE = re.compile(r'^[A-Z0-9][A-Z0-9-]{2,19}$')


def generate_faculty_id():
    """Next unique Faculty ID: ``FAC<year><zero-padded sequence>``.

    e.g. FAC20260001, FAC20260002, ... based on the highest numeric
    suffix already used this year (manual IDs in the same format are
    respected). The DB unique constraint is the final guard; callers
    retry on IntegrityError under concurrency.
    """
    prefix = f'FAC{timezone.localdate().year}'
    highest = 0
    for faculty_id in FacultyProfile.objects.filter(
        faculty_id__startswith=prefix
    ).values_list('faculty_id', flat=True):
        suffix = faculty_id[len(prefix):]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    candidate = f'{prefix}{highest + 1:04d}'
    while FacultyProfile.objects.filter(faculty_id=candidate).exists():
        highest += 1
        candidate = f'{prefix}{highest + 1:04d}'
    return candidate
