from django.urls import path

from . import views

app_name = 'faculty'

urlpatterns = [
    # Faculty accounts (admin only)
    path('manage/', views.faculty_list, name='manage_list'),
    path('manage/create/', views.faculty_create, name='create'),
    path('manage/<int:pk>/edit/', views.faculty_edit, name='edit'),
    path('manage/<int:pk>/toggle-active/', views.faculty_toggle_active, name='toggle_active'),
    # HOD accounts (admin only)
    path('hod/manage/', views.hod_list, name='hod_manage_list'),
    path('hod/manage/create/', views.hod_create, name='hod_create'),
    path('hod/manage/<int:pk>/edit/', views.hod_edit, name='hod_edit'),
    path('hod/manage/<int:pk>/toggle-active/', views.hod_toggle_active, name='hod_toggle_active'),
    # Faculty dashboard & attendance sessions
    path('dashboard/', views.faculty_dashboard_alias, name='dashboard_alias'),
    path('sessions/start/', views.session_start, name='session_start'),
    path('sessions/<int:pk>/', views.session_detail, name='session_detail'),
    path('sessions/<int:pk>/close/', views.session_close, name='session_close'),
    path('reports/', views.attendance_reports, name='reports'),
    path('students/', views.enrolled_students, name='enrolled_students'),
    path('export.csv', views.export_attendance_csv, name='export_csv'),
    path('hod/corrections/', views.hod_corrections, name='hod_corrections'),
    path('hod/corrections/<int:pk>/approve/', views.hod_correction_approve, name='hod_correction_approve'),
    path('hod/corrections/<int:pk>/reject/', views.hod_correction_reject, name='hod_correction_reject'),
]
