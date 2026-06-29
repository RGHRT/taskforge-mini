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


class TaskUploadTests(APITestCase):
    endpoint = "/api/tasks/"

    def setUp(self):
        self.temporary_media = TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        self.media_override = override_settings(MEDIA_ROOT=self.temporary_media.name)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)

    def upload(self, uploaded_file=None, **data):
        payload = dict(data)
        if uploaded_file is not None:
            payload["file"] = uploaded_file
        return self.client.post(self.endpoint, payload, format="multipart")

    def assert_error(self, response, code):
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"error"})
        self.assertEqual(set(response.data["error"]), {"code", "message"})
        self.assertEqual(response.data["error"]["code"], code)
        self.assertTrue(response.data["error"]["message"])

    def test_txt_upload_creates_pending_task(self):
        uploaded_file = SimpleUploadedFile(
            "notes.txt",
            b"TaskForge Mini",
            content_type="text/plain",
        )

        response = self.upload(uploaded_file)

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["original_filename"], "notes.txt")
        self.assertEqual(response.data["file_type"], "txt")
        self.assertEqual(response.data["file_size"], 14)
        self.assertEqual(response.data["status"], DocumentTask.Status.PENDING)
        self.assertEqual(response.data["progress"], 0)
        self.assertFalse(response.data["force_fail_once"])
        self.assertTrue(response.data["created_at"])

        task = DocumentTask.objects.get(task_id=response.data["task_id"])
        self.assertEqual(len(task.file_hash), 64)
        self.assertEqual(task.status, DocumentTask.Status.PENDING)
        self.assertEqual(len(task.parameter_hash), 64)

    def test_pdf_upload_returns_accepted(self):
        uploaded_file = SimpleUploadedFile(
            "document.pdf",
            b"%PDF-1.4\n%%EOF",
            content_type="application/pdf",
        )

        response = self.upload(uploaded_file)

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["file_type"], "pdf")
        self.assertTrue(DocumentTask.objects.filter(task_id=response.data["task_id"]).exists())

    def test_missing_file_returns_consistent_error(self):
        response = self.upload()

        self.assert_error(response, "FILE_REQUIRED")

    def test_unsupported_extension_returns_error(self):
        uploaded_file = SimpleUploadedFile(
            "archive.zip",
            b"not a supported document",
            content_type="application/octet-stream",
        )

        response = self.upload(uploaded_file)

        self.assert_error(response, "UNSUPPORTED_FILE_TYPE")

    def test_pdf_with_invalid_header_returns_error(self):
        uploaded_file = SimpleUploadedFile(
            "fake.pdf",
            b"This is not a PDF",
            content_type="application/pdf",
        )

        response = self.upload(uploaded_file)

        self.assert_error(response, "INVALID_PDF")

    def test_file_larger_than_10_mb_returns_error(self):
        uploaded_file = SimpleUploadedFile(
            "large.txt",
            b"x" * (10 * 1024 * 1024 + 1),
            content_type="text/plain",
        )

        response = self.upload(uploaded_file)

        self.assert_error(response, "FILE_TOO_LARGE")

    def test_invalid_processing_type_returns_error(self):
        uploaded_file = SimpleUploadedFile(
            "notes.txt",
            b"TaskForge Mini",
            content_type="text/plain",
        )

        response = self.upload(uploaded_file, processing_type="full_extract")

        self.assert_error(response, "INVALID_PROCESSING_TYPE")

    def test_force_fail_once_is_saved(self):
        uploaded_file = SimpleUploadedFile(
            "notes.txt",
            b"TaskForge Mini",
            content_type="text/plain",
        )

        response = self.upload(uploaded_file, force_fail_once="true")

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        task = DocumentTask.objects.get(task_id=response.data["task_id"])
        self.assertTrue(task.force_fail_once)
        self.assertTrue(response.data["force_fail_once"])

    def test_uploaded_filename_is_reduced_to_basename(self):
        uploaded_file = SimpleUploadedFile(
            "nested/path/notes.txt",
            b"TaskForge Mini",
            content_type="text/plain",
        )

        response = self.upload(uploaded_file)

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        task = DocumentTask.objects.get(task_id=response.data["task_id"])
        self.assertEqual(task.original_filename, "notes.txt")
        self.assertEqual(task.file.name.rsplit("/", 1)[-1], "notes.txt")
