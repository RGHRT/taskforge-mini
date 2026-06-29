import secrets

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


def generate_task_id() -> str:
    timestamp = timezone.now().strftime("%Y%m%d%H%M%S")
    return f"T{timestamp}{secrets.token_hex(4)}"


class DocumentTask(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        QUEUED = "QUEUED", "Queued"
        RUNNING = "RUNNING", "Running"
        RETRYING = "RETRYING", "Retrying"
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"

    task_id = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        default=generate_task_id,
    )
    original_filename = models.CharField(max_length=255)
    file = models.FileField(upload_to="documents/%Y/%m/%d/")
    file_type = models.CharField(max_length=20)
    file_size = models.PositiveBigIntegerField()
    file_hash = models.CharField(max_length=64, db_index=True)
    processing_type = models.CharField(max_length=50, default="basic_extract")
    parameter_hash = models.CharField(max_length=64, default="", blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    progress = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    current_step = models.CharField(max_length=255, default="", blank=True)
    retry_count = models.PositiveSmallIntegerField(default=0)
    max_retries = models.PositiveSmallIntegerField(default=2)
    force_fail_once = models.BooleanField(default=False)
    cache_hit = models.BooleanField(default=False)
    error_message = models.TextField(default="", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["file_hash", "processing_type", "parameter_hash"],
                name="task_hash_processing_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.task_id} - {self.original_filename} - {self.status}"


class TaskResult(models.Model):
    task = models.OneToOneField(
        DocumentTask,
        related_name="result",
        on_delete=models.CASCADE,
    )
    page_count = models.PositiveIntegerField(default=0)
    character_count = models.PositiveIntegerField(default=0)
    word_count = models.PositiveIntegerField(default=0)
    keywords = models.JSONField(default=list)
    text_preview = models.TextField(default="", blank=True)
    full_text = models.TextField(default="", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.task.task_id


class TaskLog(models.Model):
    class Level(models.TextChoices):
        INFO = "INFO", "Info"
        WARNING = "WARNING", "Warning"
        ERROR = "ERROR", "Error"

    task = models.ForeignKey(
        DocumentTask,
        related_name="logs",
        on_delete=models.CASCADE,
    )
    level = models.CharField(
        max_length=10,
        choices=Level.choices,
        default=Level.INFO,
    )
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(
                fields=["task", "created_at"],
                name="task_log_created_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.task.task_id} - {self.level} - {self.message[:50]}"
