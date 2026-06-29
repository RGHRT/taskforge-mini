from rest_framework import serializers

from .models import DocumentTask


class TaskUploadSerializer(serializers.Serializer):
    file = serializers.FileField(required=True)
    processing_type = serializers.ChoiceField(
        choices=("basic_extract",),
        default="basic_extract",
        required=False,
    )
    force_fail_once = serializers.BooleanField(default=False, required=False)


class DocumentTaskCreatedSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentTask
        fields = (
            "task_id",
            "original_filename",
            "file_type",
            "file_size",
            "status",
            "progress",
            "force_fail_once",
            "created_at",
        )
        read_only_fields = fields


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
