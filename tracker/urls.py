from django.urls import path, re_path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("register/", views.register, name="register"),
    path("projects/", views.project_list, name="project_list"),
    path("projects/add/", views.project_add, name="project_add"),
    path("projects/<int:pk>/", views.project_detail, name="project_detail"),          # URL with a parameter
    path("projects/<int:pk>/edit/", views.project_edit, name="project_edit"),
    path("projects/<int:pk>/remark/", views.remark_add, name="remark_add"),
    path("stages/<int:stage_id>/complete/", views.stage_complete, name="stage_complete"),
    re_path(r"^district/(?P<code>[A-Z]{2}\d{2})/$", views.district_detail, name="district"),  # regex URL
]
