from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.login_select, name='login'),
    path('student/login/', views.StudentLoginView.as_view(), name='student_login'),
    path('faculty/login/', views.FacultyLoginView.as_view(), name='faculty_login'),
    path('hod/login/', views.HODLoginView.as_view(), name='hod_login'),
    path('admin/login/', views.AdminLoginView.as_view(), name='admin_login'),
    path('logout/', views.RoleLogoutView.as_view(), name='logout'),
]
