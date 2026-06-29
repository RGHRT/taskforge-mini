import time

from celery import shared_task
from celery.exceptions import Retry
from django.conf import settings
from django.utils import timezone

from .exceptions import PermanentProcessingError, TemporaryProcessingError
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


def _mark_failed(
    task: DocumentTask,
    message: str,
    current_step: str = "处理失败",
) -> None:
    task.status = DocumentTask.Status.FAILED
    task.current_step = current_step
    task.error_message = message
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
        message=message,
    )


@shared_task(bind=True)
def process_document_task(self, document_task_pk: int) -> dict[str, str]:
    task = DocumentTask.objects.get(pk=document_task_pk)
    if task.status == DocumentTask.Status.SUCCESS:
        return {"status": "already_success"}

    is_retry = task.status == DocumentTask.Status.RETRYING or task.retry_count > 0
    try:
        task.status = DocumentTask.Status.RUNNING
        task.progress = 10
        task.current_step = "开始处理"
        if task.started_at is None:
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
        TaskLog.objects.create(
            task=task,
            message=(
                "Worker重新开始处理任务"
                if is_retry
                else "Worker开始处理任务"
            ),
        )
        _pause_for_demo()

        if task.force_fail_once and task.retry_count == 0:
            message = "故障演练：模拟临时处理超时"
            TaskLog.objects.create(
                task=task,
                level=TaskLog.Level.WARNING,
                message=message,
            )
            raise TemporaryProcessingError(message)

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
    except TemporaryProcessingError as exc:
        next_retry_count = task.retry_count + 1
        if next_retry_count > task.max_retries:
            message = f"超过最大重试次数：{exc}"
            _mark_failed(task, message)
            raise

        countdown = int(settings.TASK_RETRY_BASE_DELAY_SECONDS) * (
            2 ** (next_retry_count - 1)
        )
        task.retry_count = next_retry_count
        task.status = DocumentTask.Status.RETRYING
        task.current_step = f"临时错误，{countdown}秒后进行第{next_retry_count}次重试"
        task.error_message = str(exc)
        task.finished_at = None
        task.save(
            update_fields=[
                "retry_count",
                "status",
                "current_step",
                "error_message",
                "finished_at",
            ]
        )
        TaskLog.objects.create(
            task=task,
            level=TaskLog.Level.WARNING,
            message=task.current_step,
        )
        try:
            raise self.retry(
                exc=exc,
                countdown=countdown,
                max_retries=task.max_retries,
            )
        except Retry:
            raise
        except Exception:
            public_message = "临时错误发生后，重试任务发布失败"
            _mark_failed(
                task,
                public_message,
                current_step=public_message,
            )
            raise
    except PermanentProcessingError as exc:
        _mark_failed(task, f"永久处理错误：{exc}")
        raise
    except Exception as exc:
        _mark_failed(task, f"未预期处理错误：{exc}")
        raise
