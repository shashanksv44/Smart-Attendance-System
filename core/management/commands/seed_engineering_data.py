"""Seed the standard engineering academic structure.

Idempotent: safe to re-run. Creates, per branch:
- a Department + Branch (e.g. CSE / Computer Science and Engineering)
- Semesters 1-8 for the current academic year (2026-27)
- Sections A, B, C for every branch x semester combination

Usage:  python manage.py seed_engineering_data
"""

from django.core.management.base import BaseCommand

from academics.models import Branch, Department, Section, Semester, Subject

BRANCHES = [
    ('CSE', 'Computer Science and Engineering'),
    ('ISE', 'Information Science and Engineering'),
    ('ECE', 'Electronics and Communication Engineering'),
    ('EEE', 'Electrical and Electronics Engineering'),
    ('ME', 'Mechanical Engineering'),
    ('CE', 'Civil Engineering'),
    ('AIML', 'Artificial Intelligence and Machine Learning'),
]
ACADEMIC_YEAR = '2026-27'
SECTION_NAMES = ['A', 'B', 'C']
SECTION_CAPACITY = 60

# CSE Semester 5 subjects: (code, name, credits)
CSE_SEM5_SUBJECTS = [
    ('CS501', 'Software Engineering', 4),
    ('CS502', 'Artificial Intelligence', 4),
    ('CS503', 'Theory of Computation', 4),
    ('CS504', 'Computer Networks', 4),
    ('CS505', 'Research Methodology', 3),
]


class Command(BaseCommand):
    help = 'Seed engineering branches, semesters 1-8, and sections A-C (idempotent).'

    def handle(self, *args, **options):
        branches = []
        for code, name in BRANCHES:
            department, _ = Department.objects.get_or_create(
                code=code, defaults={'name': name, 'is_active': True})
            branch, _ = Branch.objects.get_or_create(
                department=department, code=code,
                defaults={'name': name, 'is_active': True})
            branches.append(branch)

        semesters = []
        for number in range(1, 9):
            semester, _ = Semester.objects.get_or_create(
                academic_year=ACADEMIC_YEAR, semester_number=number,
                defaults={'is_active': True})
            semesters.append(semester)

        created_sections = 0
        for branch in branches:
            for semester in semesters:
                for name in SECTION_NAMES:
                    _section, created = Section.objects.get_or_create(
                        branch=branch, semester=semester, name=name,
                        defaults={'capacity': SECTION_CAPACITY, 'is_active': True})
                    created_sections += int(created)

        # CSE Semester 5 subjects (SE, AI, TOC, CN, RM).
        cse_branch = next(b for b in branches if b.code == 'CSE')
        created_subjects = 0
        for code, name, credits in CSE_SEM5_SUBJECTS:
            _subject, created = Subject.objects.get_or_create(
                code=code,
                defaults={
                    'name': name, 'department': cse_branch.department,
                    'semester_number': 5, 'credits': credits, 'is_active': True,
                })
            created_subjects += int(created)

        self.stdout.write(self.style.SUCCESS(
            f'Seeded {Department.objects.count()} departments, '
            f'{Branch.objects.count()} branches, '
            f'{Semester.objects.count()} semesters, '
            f'{Section.objects.count()} sections '
            f'({created_sections} sections created this run), '
            f'{Subject.objects.count()} subjects '
            f'({created_subjects} CSE Sem-5 subjects created this run).'
        ))
