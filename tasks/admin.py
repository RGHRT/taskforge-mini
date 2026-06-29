from django.contrib import admin

from .models import DocumentTask, TaskLog, TaskResult


@admin.register(DocumentTask)
class DocumentTaskAdmin(admin.ModelAdmin):
    list_display = (
        "task_id",
        "original_filename",
        "status",
        "progress",
        "retry_count",
        "cache_hit",
        "created_at",
    )
    list_filter = ("status", "cache_hit")


admin.site.register(TaskResult)
admin.site.register(TaskLog)
