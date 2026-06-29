from django.urls import path

from .views import TaskCreateView, health_check


urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("tasks/", TaskCreateView.as_view(), name="task-create"),
]
