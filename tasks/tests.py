from tempfile import TemporaryDirectory

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .models import DocumentTask, TaskLog, TaskResult


class HealthCheckTests(APITestCase):
    def test_health_check(self):
        response = self.client.get("/api/health/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "ok")
        self.assertEqual(response.data["service"], "taskforge-mini")


class TaskModelTests(TestCase):
    def setUp(self):
        self.temporary_media = TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        self.media_override = override_settings(MEDIA_ROOT=self.temporary_media.name)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)

    def create_task(self, **overrides):
        values = {
            "original_filename": "example.txt",
            "file": SimpleUploadedFile(
                "example.txt",
                b"TaskForge Mini",
                content_type="text/plain",
            ),
            "file_type": "txt",
            "file_size": 14,
            "file_hash": "a" * 64,
        }
        values.update(overrides)
        return DocumentTask.objects.create(**values)

    def test_document_task_defaults_and_generated_id(self):
        task = self.create_task()

        self.assertEqual(task.status, DocumentTask.Status.PENDING)
        self.assertEqual(task.progress, 0)
        self.assertTrue(task.task_id)

    def test_result_is_available_from_task(self):
        task = self.create_task()
        result = TaskResult.objects.create(task=task)

        self.assertEqual(task.result, result)

    def test_logs_are_available_from_task(self):
        task = self.create_task()
        log = TaskLog.objects.create(task=task, message="Task created")

        self.assertEqual(task.logs.get(), log)

    def test_related_objects_are_deleted_with_task(self):
        task = self.create_task()
        result = TaskResult.objects.create(task=task)
        log = TaskLog.objects.create(task=task, message="Task created")
        result_id = result.pk
        log_id = log.pk

        task.delete()

        self.assertFalse(TaskResult.objects.filter(pk=result_id).exists())
        self.assertFalse(TaskLog.objects.filter(pk=log_id).exists())

    def test_progress_above_100_fails_validation(self):
        task = self.create_task(progress=101)

        with self.assertRaises(ValidationError):
            task.full_clean()
