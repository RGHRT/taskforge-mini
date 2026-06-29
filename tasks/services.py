import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from django.core.files.uploadedfile import UploadedFile
from django.db import transaction

from .models import DocumentTask, TaskLog


logger = logging.getLogger(__name__)


REUSE_MESSAGE = "检测到相同文件和处理参数，已复用历史结果"


MAX_FILE_SIZE = 10 * 1024 * 1024
ALLOWED_FILE_TYPES = {".pdf": "pdf", ".txt": "txt"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "text/plain",
    "application/octet-stream",
}


class TaskCreationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class TaskCreationOutcome:
    task: DocumentTask
    reused: bool


def _readable_basename(filename: str) -> str:
    basename = Path(filename.replace("\\", "/")).name
    if not basename:
        raise TaskCreationError("INVALID_REQUEST", "The uploaded file has no valid name.")
    return basename


def validate_uploaded_file(uploaded_file: UploadedFile) -> tuple[str, str]:
    original_filename = _readable_basename(str(uploaded_file.name))
    extension = Path(original_filename).suffix.lower()
    file_type = ALLOWED_FILE_TYPES.get(extension)
    if file_type is None:
        raise TaskCreationError(
            "UNSUPPORTED_FILE_TYPE",
            "Only PDF and TXT files are supported.",
        )

    if uploaded_file.size > MAX_FILE_SIZE:
        raise TaskCreationError(
            "FILE_TOO_LARGE",
            "The uploaded file must not exceed 10 MB.",
        )

    mime_type = (uploaded_file.content_type or "").split(";", 1)[0].strip().lower()
    if mime_type not in ALLOWED_MIME_TYPES:
        raise TaskCreationError(
            "UNSUPPORTED_FILE_TYPE",
            "The uploaded file MIME type is not supported.",
        )

    try:
        uploaded_file.seek(0)
        if file_type == "pdf" and not uploaded_file.read(4).startswith(b"%PDF"):
            raise TaskCreationError("INVALID_PDF", "The uploaded PDF header is invalid.")
        if file_type == "txt":
            uploaded_file.read(1)
        uploaded_file.seek(0)
    except TaskCreationError:
        uploaded_file.seek(0)
        raise
    except (OSError, ValueError) as exc:
        raise TaskCreationError(
            "INVALID_REQUEST",
            "The uploaded file could not be read.",
        ) from exc

    return original_filename, file_type


def calculate_sha256(uploaded_file: UploadedFile) -> str:
    digest = hashlib.sha256()
    try:
        for chunk in uploaded_file.chunks():
            digest.update(chunk)
    except (OSError, ValueError) as exc:
        raise TaskCreationError(
            "INVALID_REQUEST",
            "The uploaded file could not be read.",
        ) from exc
    finally:
        uploaded_file.seek(0)
    return digest.hexdigest()


def calculate_parameter_hash(processing_type: str) -> str:
    return hashlib.sha256(processing_type.encode("utf-8")).hexdigest()


def find_reusable_task(
    *,
    file_hash: str,
    processing_type: str,
    parameter_hash: str,
) -> DocumentTask | None:
    return (
        DocumentTask.objects.select_for_update()
        .filter(
            file_hash=file_hash,
            processing_type=processing_type,
            parameter_hash=parameter_hash,
            status=DocumentTask.Status.SUCCESS,
            result__isnull=False,
        )
        .order_by("-finished_at", "-created_at", "-pk")
        .first()
    )


def enqueue_document_task(document_task_pk: int) -> None:
    from .tasks import process_document_task

    DocumentTask.objects.filter(pk=document_task_pk).update(
        status=DocumentTask.Status.QUEUED,
        current_step="等待Worker处理",
    )
    try:
        process_document_task.delay(document_task_pk)
    except Exception as exc:
        DocumentTask.objects.filter(pk=document_task_pk).update(
            status=DocumentTask.Status.PENDING,
            current_step="任务投递失败，等待重新投递",
        )
        TaskLog.objects.create(
            task_id=document_task_pk,
            level=TaskLog.Level.ERROR,
            message=f"任务投递失败：{exc}",
        )
        logger.exception("Failed to enqueue document task %s", document_task_pk)
        return

    TaskLog.objects.create(
        task_id=document_task_pk,
        level=TaskLog.Level.INFO,
        message="任务已投递，等待Worker处理",
    )


@transaction.atomic
def create_document_task(
    *,
    uploaded_file: UploadedFile,
    processing_type: str = "basic_extract",
    force_fail_once: bool = False,
) -> TaskCreationOutcome:
    if processing_type != "basic_extract":
        raise TaskCreationError(
            "INVALID_PROCESSING_TYPE",
            "Only basic_extract processing is supported.",
        )

    original_filename, file_type = validate_uploaded_file(uploaded_file)
    file_hash = calculate_sha256(uploaded_file)
    parameter_hash = calculate_parameter_hash(processing_type)

    reusable_task = find_reusable_task(
        file_hash=file_hash,
        processing_type=processing_type,
        parameter_hash=parameter_hash,
    )
    if reusable_task is not None:
        reusable_task.cache_hit = True
        reusable_task.save(update_fields=["cache_hit"])
        TaskLog.objects.create(
            task=reusable_task,
            level=TaskLog.Level.INFO,
            message="相同文件和处理参数再次提交，命中历史结果",
        )
        return TaskCreationOutcome(task=reusable_task, reused=True)

    uploaded_file.name = original_filename

    task = DocumentTask.objects.create(
        original_filename=original_filename,
        file=uploaded_file,
        file_type=file_type,
        file_size=uploaded_file.size,
        file_hash=file_hash,
        processing_type=processing_type,
        parameter_hash=parameter_hash,
        force_fail_once=force_fail_once,
    )
    TaskLog.objects.create(
        task=task,
        level=TaskLog.Level.INFO,
        message="任务已创建，等待投递",
    )
    transaction.on_commit(lambda: enqueue_document_task(task.pk))
    return TaskCreationOutcome(task=task, reused=False)
