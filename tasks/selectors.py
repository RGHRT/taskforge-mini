from typing import TypedDict

from django.db.models import Count, Exists, OuterRef, Q, QuerySet

from .models import DocumentTask, TaskLog, TaskResult


class TaskSummary(TypedDict):
    total: int
    pending: int
    queued: int
    running: int
    retrying: int
    success: int
    failed: int


def get_task_summary() -> TaskSummary:
    values = DocumentTask.objects.aggregate(
        total=Count("pk"),
        pending=Count("pk", filter=Q(status=DocumentTask.Status.PENDING)),
        queued=Count("pk", filter=Q(status=DocumentTask.Status.QUEUED)),
        running=Count("pk", filter=Q(status=DocumentTask.Status.RUNNING)),
        retrying=Count("pk", filter=Q(status=DocumentTask.Status.RETRYING)),
        success=Count("pk", filter=Q(status=DocumentTask.Status.SUCCESS)),
        failed=Count("pk", filter=Q(status=DocumentTask.Status.FAILED)),
    )
    return TaskSummary(**values)


def get_recent_tasks(status_value: str | None = None) -> QuerySet[DocumentTask]:
    result_exists = TaskResult.objects.filter(task_id=OuterRef("pk"))
    queryset = DocumentTask.objects.annotate(
        has_result_value=Exists(result_exists)
    ).order_by("-created_at", "-pk")
    if status_value is not None:
        queryset = queryset.filter(status=status_value)
    return queryset[:50]


def get_task_and_result(
    task_id: str,
) -> tuple[DocumentTask | None, TaskResult | None]:
    task = (
        DocumentTask.objects.select_related("result")
        .filter(task_id=task_id)
        .first()
    )
    if task is None:
        return None, None
    try:
        return task, task.result
    except TaskResult.DoesNotExist:
        return task, None


def get_task_by_task_id(task_id: str) -> DocumentTask | None:
    return DocumentTask.objects.filter(task_id=task_id).first()


def get_recent_task_logs(
    task: DocumentTask,
    level: str | None = None,
) -> list[TaskLog]:
    queryset = TaskLog.objects.filter(task=task)
    if level is not None:
        queryset = queryset.filter(level=level)
    recent_logs = list(queryset.order_by("-created_at", "-pk")[:100])
    recent_logs.reverse()
    return recent_logs
