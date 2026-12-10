from datetime import date, time

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

from academics.models import (
    Branch,
    ClassAssignment,
    Department,
    Section,
    Semester,
    Subject,
)
from attendance.models import AttendanceRecord, AttendanceSession
from core.models import AuditLog
from faculty.models import FacultyProfile, HODProfile
from students.models import StudentEnrollment, StudentProfile


class DatabaseIntegrityTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.department = Department.objects.create(name='Computer Science', code='CSE')
        self.branch = Branch.objects.create(
            department=self.department, name='Computer Science', code='CSE'
        )
        self.semester = Semester.objects.create(semester_number=3, academic_year='2026-27')
        self.section = Section.objects.create(
            branch=self.branch, semester=self.semester, name='A'
        )
        self.subject = Subject.objects.create(
            code='CS301', name='Database Systems',
            department=self.department, semester_number=3,
        )

        faculty_user = self.User.objects.create_user(
            username='faculty1', password='Passw0rd123', role=self.User.Role.FACULTY
        )
        self.faculty = FacultyProfile.objects.create(
            user=faculty_user, faculty_id='FAC001', department=self.department
        )

        student_user = self.User.objects.create_user(
            username='student1', password='Passw0rd123', role=self.User.Role.STUDENT
        )
        self.student = StudentProfile.objects.create(
            user=student_user, usn='1NT24CS001', department=self.department,
            branch=self.branch, current_semester=self.semester,
        )
        self.enrollment = StudentEnrollment.objects.create(
            student=self.student, section=self.section, semester=self.semester
        )
        self.assignment = ClassAssignment.objects.create(
            faculty=self.faculty, subject=self.subject, section=self.section
        )
        self.session = AttendanceSession.objects.create(
            class_assignment=self.assignment, conducted_by=self.faculty,
            date=date(2026, 12, 10), start_time=time(9, 0), end_time=time(10, 0),
        )
        self.record = AttendanceRecord.objects.create(
            session=self.session, student=self.student,
            status=AttendanceRecord.Status.PRESENT,
        )

    def test_custom_user_model_configured(self):
        self.assertEqual(settings.AUTH_USER_MODEL, 'accounts.User')
        self.assertEqual(get_user_model()._meta.label_lower, 'accounts.user')

    def test_duplicate_usn_rejected(self):
        user2 = self.User.objects.create_user(
            username='student2', password='Passw0rd123', role=self.User.Role.STUDENT
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StudentProfile.objects.create(
                    user=user2, usn='1NT24CS001',
                    department=self.department, branch=self.branch,
                )

    def test_duplicate_faculty_id_rejected(self):
        user2 = self.User.objects.create_user(
            username='faculty2', password='Passw0rd123', role=self.User.Role.FACULTY
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FacultyProfile.objects.create(
                    user=user2, faculty_id='FAC001', department=self.department
                )

    def test_duplicate_attendance_record_rejected(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AttendanceRecord.objects.create(
                    session=self.session, student=self.student,
                    status=AttendanceRecord.Status.ABSENT,
                )

    def test_duplicate_enrollment_per_semester_rejected(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StudentEnrollment.objects.create(
                    student=self.student, section=self.section,
                    semester=self.semester,
                )

    def test_duplicate_class_assignment_rejected(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ClassAssignment.objects.create(
                    faculty=self.faculty, subject=self.subject, section=self.section
                )

    def test_only_one_hod_per_department(self):
        hod_user = self.User.objects.create_user(
            username='hod1', password='Passw0rd123', role=self.User.Role.HOD
        )
        HODProfile.objects.create(user=hod_user, department=self.department)

        hod_user2 = self.User.objects.create_user(
            username='hod2', password='Passw0rd123', role=self.User.Role.HOD
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                HODProfile.objects.create(user=hod_user2, department=self.department)

    def test_audit_log_recorded(self):
        log = AuditLog.objects.create(
            actor=self.student.user, action='attendance.marked',
            model_name='AttendanceRecord', object_id=self.record.id,
            description='Marked present',
        )
        self.assertEqual(log.actor.username, 'student1')
