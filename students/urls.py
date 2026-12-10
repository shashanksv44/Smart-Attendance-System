from django.urls import path

from . import views

app_name = 'students'

urlpatterns = [
    path('register/', views.register_student, name='register'),
    path('profile/', views.profile_edit, name='profile'),
    # Admin management: assign students to classes
    path('manage/enrollments/', views.enrollment_list, name='enrollment_list'),
    path('manage/enrollments/create/', views.enrollment_create, name='enrollment_create'),
    path('manage/enrollments/<int:pk>/edit/', views.enrollment_edit, name='enrollment_edit'),
    path('manage/enrollments/<int:pk>/toggle-active/', views.enrollment_toggle_active, name='enrollment_toggle_active'),
]
