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
