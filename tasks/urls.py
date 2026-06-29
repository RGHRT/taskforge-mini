from django.urls import path

from .views import TaskCreateView, TaskDetailView, health_check


urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("tasks/", TaskCreateView.as_view(), name="task-create"),
    path("tasks/<str:task_id>/", TaskDetailView.as_view(), name="task-detail"),
]
