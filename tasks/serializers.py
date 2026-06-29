from rest_framework import serializers

from .models import DocumentTask, TaskLog, TaskResult
from .services import REUSE_MESSAGE, TaskCreationOutcome


class TaskUploadSerializer(serializers.Serializer):
    file = serializers.FileField(required=True)
    processing_type = serializers.ChoiceField(
        choices=("basic_extract",),
        default="basic_extract",
        required=False,
    )
    force_fail_once = serializers.BooleanField(default=False, required=False)


class TaskListQuerySerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=DocumentTask.Status.values,
        required=False,
    )


class ResultQuerySerializer(serializers.Serializer):
    include_full_text = serializers.BooleanField(default=False, required=False)


class TaskLogQuerySerializer(serializers.Serializer):
    level = serializers.ChoiceField(choices=TaskLog.Level.values, required=False)


class TaskCreationOutcomeSerializer(serializers.Serializer):
    task_id = serializers.CharField(source="task.task_id", read_only=True)
    original_filename = serializers.CharField(
        source="task.original_filename",
        read_only=True,
    )
    file_type = serializers.CharField(source="task.file_type", read_only=True)
    file_size = serializers.IntegerField(source="task.file_size", read_only=True)
    status = serializers.CharField(source="task.status", read_only=True)
    progress = serializers.IntegerField(source="task.progress", read_only=True)
    cache_hit = serializers.BooleanField(source="task.cache_hit", read_only=True)
    force_fail_once = serializers.BooleanField(
        source="task.force_fail_once",
        read_only=True,
    )
    created_at = serializers.DateTimeField(source="task.created_at", read_only=True)
    reused = serializers.BooleanField(read_only=True)
    message = serializers.SerializerMethodField()

    def get_message(self, obj: TaskCreationOutcome) -> str:
        return REUSE_MESSAGE if obj.reused else ""

    def to_representation(self, instance: TaskCreationOutcome) -> dict:
        representation = super().to_representation(instance)
        if not instance.reused:
            representation.pop("message", None)
        return representation


class DocumentTaskDetailSerializer(serializers.ModelSerializer):
    has_result = serializers.SerializerMethodField()

    class Meta:
        model = DocumentTask
        fields = (
            "task_id",
            "original_filename",
            "file_type",
            "file_size",
            "status",
            "progress",
            "current_step",
            "retry_count",
            "max_retries",
            "cache_hit",
            "error_message",
            "created_at",
            "started_at",
            "finished_at",
            "has_result",
        )
        read_only_fields = fields

    def get_has_result(self, obj: DocumentTask) -> bool:
        return hasattr(obj, "result")


class TaskListSerializer(serializers.ModelSerializer):
    has_result = serializers.BooleanField(source="has_result_value", read_only=True)

    class Meta:
        model = DocumentTask
        fields = (
            "task_id",
            "original_filename",
            "file_type",
            "file_size",
            "status",
            "progress",
            "current_step",
            "retry_count",
            "max_retries",
            "cache_hit",
            "created_at",
            "started_at",
            "finished_at",
            "has_result",
        )
        read_only_fields = fields


class TaskSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    pending = serializers.IntegerField()
    queued = serializers.IntegerField()
    running = serializers.IntegerField()
    retrying = serializers.IntegerField()
    success = serializers.IntegerField()
    failed = serializers.IntegerField()


class TaskListResponseSerializer(serializers.Serializer):
    summary = TaskSummarySerializer()
    tasks = TaskListSerializer(many=True)


class TaskResultSerializer(serializers.ModelSerializer):
    task_id = serializers.CharField(source="task.task_id", read_only=True)
    status = serializers.CharField(source="task.status", read_only=True)

    class Meta:
        model = TaskResult
        fields = (
            "task_id",
            "status",
            "page_count",
            "character_count",
            "word_count",
            "keywords",
            "text_preview",
            "full_text",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def to_representation(self, instance: TaskResult) -> dict:
        representation = super().to_representation(instance)
        if not self.context.get("include_full_text", False):
            representation.pop("full_text", None)
        return representation


class TaskLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskLog
        fields = ("level", "message", "created_at")
        read_only_fields = fields


class TaskLogResponseSerializer(serializers.Serializer):
    task_id = serializers.CharField()
    logs = TaskLogSerializer(many=True)
