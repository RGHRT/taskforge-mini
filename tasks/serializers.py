from rest_framework import serializers

from .models import DocumentTask
from .services import REUSE_MESSAGE, TaskCreationOutcome


class TaskUploadSerializer(serializers.Serializer):
    file = serializers.FileField(required=True)
    processing_type = serializers.ChoiceField(
        choices=("basic_extract",),
        default="basic_extract",
        required=False,
    )
    force_fail_once = serializers.BooleanField(default=False, required=False)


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
