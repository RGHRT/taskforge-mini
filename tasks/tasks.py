import time

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from .models import DocumentTask, TaskLog, TaskResult
from .parsers import build_document_statistics, parse_document


def _pause_for_demo() -> None:
    delay = max(0.0, float(settings.TASK_DEMO_STEP_DELAY_SECONDS))
    if delay:
        time.sleep(delay)


def _update_progress(task: DocumentTask, progress: int, current_step: str) -> None:
    task.progress = progress
    task.current_step = current_step
    task.save(update_fields=["progress", "current_step"])
    TaskLog.objects.create(
        task=task,
        level=TaskLog.Level.INFO,
        message=f"{current_step}（{progress}%）",
    )
    _pause_for_demo()


@shared_task
def process_document_task(document_task_pk: int) -> dict[str, str]:
    task = DocumentTask.objects.get(pk=document_task_pk)
    if task.status == DocumentTask.Status.SUCCESS:
        return {"status": "already_success"}

    try:
        task.status = DocumentTask.Status.RUNNING
        task.progress = 10
        task.current_step = "开始处理"
        task.started_at = timezone.now()
        task.finished_at = None
        task.error_message = ""
        task.save(
            update_fields=[
                "status",
                "progress",
                "current_step",
                "started_at",
                "finished_at",
                "error_message",
            ]
        )
        TaskLog.objects.create(task=task, message="Worker开始处理任务")
        _pause_for_demo()

        _update_progress(task, 30, "正在读取文件")
        parsed = parse_document(task)
        _update_progress(task, 60, "正在提取文本")
        if parsed.warning:
            TaskLog.objects.create(
                task=task,
                level=TaskLog.Level.WARNING,
                message=parsed.warning,
            )

        statistics = build_document_statistics(parsed)
        _update_progress(task, 80, "正在统计结果")
        TaskResult.objects.update_or_create(task=task, defaults=statistics)

        task.status = DocumentTask.Status.SUCCESS
        task.progress = 100
        task.current_step = "处理完成"
        task.finished_at = timezone.now()
        task.error_message = ""
        task.save(
            update_fields=[
                "status",
                "progress",
                "current_step",
                "finished_at",
                "error_message",
            ]
        )
        TaskLog.objects.create(task=task, message="文档处理成功（100%）")
        return {"status": "success"}
    except Exception as exc:
        task.status = DocumentTask.Status.FAILED
        task.current_step = "处理失败"
        task.error_message = str(exc)
        task.finished_at = timezone.now()
        task.save(
            update_fields=[
                "status",
                "current_step",
                "error_message",
                "finished_at",
            ]
        )
        TaskLog.objects.create(
            task=task,
            level=TaskLog.Level.ERROR,
            message=f"文档处理失败：{exc}",
        )
        raise
