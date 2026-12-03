"""URL routes.

Core mounts this module at /api/vg_care_task/ via the PLUGIN_APPS loop in
config/urls.py. Do not repeat that prefix here.
"""

from django.urls import path

from vg_care_task import views

urlpatterns = [
    path("", views.TaskListView.as_view(), name="vg_care_task-list"),
    path("<uuid:task_id>/", views.TaskDetailView.as_view(), name="vg_care_task-detail"),
]
