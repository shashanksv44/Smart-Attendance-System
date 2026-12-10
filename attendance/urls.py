from django.urls import path

from . import views

app_name = 'attendance'

urlpatterns = [
    path('scanner/', views.qr_scanner, name='scanner'),
    path('scan/<str:token>/', views.scan_qr, name='scan'),
    path('scan/<str:token>/identify/', views.identify_student_endpoint, name='identify'),
    path('validate-token/', views.validate_qr_token_endpoint, name='validate_token'),
    path('scanner/face/', views.verify_face_endpoint, name='verify_face'),
    path('scanner/finalize/', views.finalize_attendance_endpoint, name='finalize'),
    path('corrections/request/<int:record_id>/', views.request_correction, name='correction_request'),
]
