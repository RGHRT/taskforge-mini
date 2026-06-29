from django.urls import path

from .views import (
    TaskCreateView,
    TaskDetailView,
    TaskLogView,
    TaskResultView,
    health_check,
)


urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("tasks/", TaskCreateView.as_view(), name="task-create"),
    path("tasks/<str:task_id>/result/", TaskResultView.as_view(), name="task-result"),
    path("tasks/<str:task_id>/logs/", TaskLogView.as_view(), name="task-logs"),
    path("tasks/<str:task_id>/", TaskDetailView.as_view(), name="task-detail"),
]
