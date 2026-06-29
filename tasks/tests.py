import hashlib
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf
from celery.exceptions import Retry
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from config import celery_app
from .exceptions import TemporaryProcessingError
from .models import DocumentTask, TaskLog, TaskResult
from .parsers import DocumentParseError
from .services import calculate_parameter_hash
from .tasks import process_document_task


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
        self.delay_patcher = patch("tasks.tasks.process_document_task.delay")
        self.mock_delay = self.delay_patcher.start()
        self.addCleanup(self.delay_patcher.stop)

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

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.upload(uploaded_file)

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["original_filename"], "notes.txt")
        self.assertEqual(response.data["file_type"], "txt")
        self.assertEqual(response.data["file_size"], 14)
        self.assertEqual(response.data["status"], DocumentTask.Status.PENDING)
        self.assertEqual(response.data["progress"], 0)
        self.assertFalse(response.data["cache_hit"])
        self.assertFalse(response.data["reused"])
        self.assertFalse(response.data["force_fail_once"])
        self.assertTrue(response.data["created_at"])

        task = DocumentTask.objects.get(task_id=response.data["task_id"])
        self.assertEqual(len(task.file_hash), 64)
        self.assertEqual(task.status, DocumentTask.Status.QUEUED)
        self.assertEqual(len(task.parameter_hash), 64)
        self.assertEqual(len(callbacks), 1)
        self.mock_delay.assert_called_once_with(task.pk)
        self.assertTrue(task.logs.filter(level=TaskLog.Level.INFO).exists())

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

    def create_historical_task(
        self,
        content,
        *,
        filename="historical.txt",
        status_value=DocumentTask.Status.SUCCESS,
        processing_type="basic_extract",
        parameter_hash=None,
        finished_at=None,
        with_result=True,
    ):
        task = DocumentTask.objects.create(
            original_filename=filename,
            file=SimpleUploadedFile(filename, content, content_type="text/plain"),
            file_type="txt",
            file_size=len(content),
            file_hash=hashlib.sha256(content).hexdigest(),
            processing_type=processing_type,
            parameter_hash=(
                calculate_parameter_hash("basic_extract")
                if parameter_hash is None
                else parameter_hash
            ),
            status=status_value,
            progress=100 if status_value == DocumentTask.Status.SUCCESS else 50,
            finished_at=finished_at,
        )
        if with_result:
            TaskResult.objects.create(task=task, full_text="historical result")
        return task

    def test_matching_successful_result_is_reused_without_file_or_celery(self):
        content = b"identical document content"
        historical_task = self.create_historical_task(content)
        files_before = {
            path for path in Path(self.temporary_media.name).rglob("*") if path.is_file()
        }
        task_count_before = DocumentTask.objects.count()
        uploaded_file = SimpleUploadedFile(
            "different-name.txt",
            content,
            content_type="text/plain",
        )

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.upload(uploaded_file)

        files_after = {
            path for path in Path(self.temporary_media.name).rglob("*") if path.is_file()
        }
        historical_task.refresh_from_db()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["task_id"], historical_task.task_id)
        self.assertEqual(response.data["status"], DocumentTask.Status.SUCCESS)
        self.assertEqual(response.data["progress"], 100)
        self.assertTrue(response.data["cache_hit"])
        self.assertTrue(response.data["reused"])
        self.assertTrue(response.data["message"])
        self.assertTrue(historical_task.cache_hit)
        self.assertEqual(historical_task.result.full_text, "historical result")
        self.assertEqual(DocumentTask.objects.count(), task_count_before)
        self.assertEqual(files_after, files_before)
        self.assertEqual(len(callbacks), 0)
        self.mock_delay.assert_not_called()
        self.assertTrue(
            historical_task.logs.filter(
                level=TaskLog.Level.INFO,
                message__contains="命中历史结果",
            ).exists()
        )

    def test_failed_and_running_tasks_are_not_reused(self):
        for task_status in (
            DocumentTask.Status.FAILED,
            DocumentTask.Status.RUNNING,
        ):
            with self.subTest(status=task_status):
                content = f"content-{task_status}".encode("utf-8")
                historical_task = self.create_historical_task(
                    content,
                    status_value=task_status,
                )
                response = self.upload(
                    SimpleUploadedFile(
                        "again.txt",
                        content,
                        content_type="text/plain",
                    )
                )

                self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
                self.assertFalse(response.data["cache_hit"])
                self.assertFalse(response.data["reused"])
                self.assertNotEqual(response.data["task_id"], historical_task.task_id)

    def test_different_processing_type_is_not_reused(self):
        content = b"processing type matters"
        historical_task = self.create_historical_task(
            content,
            processing_type="different_processing",
        )

        response = self.upload(
            SimpleUploadedFile("again.txt", content, content_type="text/plain")
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertNotEqual(response.data["task_id"], historical_task.task_id)

    def test_different_parameter_hash_is_not_reused(self):
        content = b"parameter hash matters"
        historical_task = self.create_historical_task(
            content,
            parameter_hash="f" * 64,
        )

        response = self.upload(
            SimpleUploadedFile("again.txt", content, content_type="text/plain")
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertNotEqual(response.data["task_id"], historical_task.task_id)

    def test_success_without_result_is_not_reused(self):
        content = b"missing result"
        historical_task = self.create_historical_task(content, with_result=False)

        response = self.upload(
            SimpleUploadedFile("again.txt", content, content_type="text/plain")
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertNotEqual(response.data["task_id"], historical_task.task_id)

    def test_most_recent_matching_success_is_reused(self):
        content = b"multiple historical results"
        older = self.create_historical_task(
            content,
            filename="older.txt",
            finished_at=timezone.now() - timedelta(days=1),
        )
        newer = self.create_historical_task(
            content,
            filename="newer.txt",
            finished_at=timezone.now(),
        )

        response = self.upload(
            SimpleUploadedFile("latest-name.txt", content, content_type="text/plain")
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["task_id"], newer.task_id)
        self.assertNotEqual(response.data["task_id"], older.task_id)


class CeleryConfigurationTests(TestCase):
    def test_celery_configuration_loads_from_django(self):
        self.assertEqual(celery_app.main, "config")
        self.assertEqual(settings.CELERY_TASK_SERIALIZER, "json")
        self.assertEqual(settings.CELERY_ACCEPT_CONTENT, ["json"])
        self.assertTrue(settings.CELERY_TASK_IGNORE_RESULT)
        self.assertEqual(settings.CELERY_TIMEZONE, settings.TIME_ZONE)


@override_settings(
    TASK_DEMO_STEP_DELAY_SECONDS=0,
    TASK_RETRY_BASE_DELAY_SECONDS=3,
)
class DocumentProcessingTests(APITestCase):
    def setUp(self):
        self.temporary_media = TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        self.media_override = override_settings(MEDIA_ROOT=self.temporary_media.name)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)

    def create_task(self, filename, content, file_type, content_type):
        return DocumentTask.objects.create(
            original_filename=filename,
            file=SimpleUploadedFile(filename, content, content_type=content_type),
            file_type=file_type,
            file_size=len(content),
            file_hash="b" * 64,
        )

    def create_pdf(self):
        document = pymupdf.open()
        first_page = document.new_page()
        first_page.insert_text((72, 72), "First PDF page")
        second_page = document.new_page()
        second_page.insert_text((72, 72), "Second PDF page")
        content = document.tobytes()
        document.close()
        return content

    def test_txt_task_creates_and_updates_result(self):
        task = self.create_task(
            "notes.txt",
            "Hello TaskForge 任务".encode("utf-8"),
            "txt",
            "text/plain",
        )
        existing_result = TaskResult.objects.create(task=task, full_text="old")

        process_document_task(task.pk)

        task.refresh_from_db()
        result = task.result
        self.assertFalse(task.force_fail_once)
        self.assertEqual(result.pk, existing_result.pk)
        self.assertIn("Hello TaskForge", result.full_text)
        self.assertEqual(result.page_count, 1)
        self.assertGreater(result.character_count, 0)
        self.assertGreater(result.word_count, 0)
        self.assertEqual(task.status, DocumentTask.Status.SUCCESS)
        self.assertEqual(task.progress, 100)

    def test_pdf_task_uses_real_page_count_and_text(self):
        content = self.create_pdf()
        task = self.create_task(
            "document.pdf",
            content,
            "pdf",
            "application/pdf",
        )

        process_document_task(task.pk)

        task.refresh_from_db()
        self.assertEqual(task.status, DocumentTask.Status.SUCCESS)
        self.assertEqual(task.result.page_count, 2)
        self.assertIn("First PDF page", task.result.full_text)
        self.assertIn("Second PDF page", task.result.full_text)

    def test_repeating_successful_task_does_not_create_another_result(self):
        task = self.create_task(
            "notes.txt",
            b"repeatable result",
            "txt",
            "text/plain",
        )
        process_document_task(task.pk)
        result_pk = task.result.pk

        process_document_task(task.pk)

        self.assertEqual(TaskResult.objects.filter(task=task).count(), 1)
        self.assertEqual(task.result.pk, result_pk)

    def test_parse_failure_marks_task_failed_and_logs_error(self):
        task = self.create_task(
            "missing.txt",
            b"this file will be deleted",
            "txt",
            "text/plain",
        )
        task.file.delete(save=False)

        with patch.object(process_document_task, "retry") as retry_mock:
            with self.assertRaises(DocumentParseError):
                process_document_task(task.pk)

        task.refresh_from_db()
        self.assertEqual(task.status, DocumentTask.Status.FAILED)
        self.assertEqual(task.retry_count, 0)
        self.assertTrue(task.error_message)
        self.assertIsNotNone(task.finished_at)
        self.assertTrue(task.logs.filter(level=TaskLog.Level.ERROR).exists())
        retry_mock.assert_not_called()

    def test_force_fail_once_retries_once_then_succeeds(self):
        task = self.create_task(
            "retry.txt",
            b"temporary failure then success",
            "txt",
            "text/plain",
        )
        task.force_fail_once = True
        task.save(update_fields=["force_fail_once"])

        with patch.object(
            process_document_task,
            "retry",
            side_effect=Retry(),
        ) as retry_mock:
            with self.assertRaises(Retry):
                process_document_task(task.pk)

        task.refresh_from_db()
        self.assertEqual(task.status, DocumentTask.Status.RETRYING)
        self.assertEqual(task.retry_count, 1)
        self.assertIsNone(task.finished_at)
        self.assertTrue(task.logs.filter(level=TaskLog.Level.WARNING).exists())
        retry_mock.assert_called_once()
        self.assertEqual(retry_mock.call_args.kwargs["countdown"], 3)

        process_document_task(task.pk)

        task.refresh_from_db()
        self.assertEqual(task.status, DocumentTask.Status.SUCCESS)
        self.assertEqual(task.retry_count, 1)
        self.assertTrue(task.force_fail_once)
        self.assertEqual(task.progress, 100)
        self.assertEqual(TaskResult.objects.filter(task=task).count(), 1)
        self.assertTrue(
            task.logs.filter(message="Worker重新开始处理任务").exists()
        )

    def test_second_temporary_failure_uses_six_second_countdown(self):
        task = self.create_task(
            "retry-again.txt",
            b"temporary failure",
            "txt",
            "text/plain",
        )
        task.retry_count = 1
        task.status = DocumentTask.Status.RETRYING
        task.save(update_fields=["retry_count", "status"])

        with patch("tasks.tasks.parse_document") as parse_mock:
            parse_mock.side_effect = TemporaryProcessingError("service unavailable")
            with patch.object(
                process_document_task,
                "retry",
                side_effect=Retry(),
            ) as retry_mock:
                with self.assertRaises(Retry):
                    process_document_task(task.pk)

        task.refresh_from_db()
        self.assertEqual(task.status, DocumentTask.Status.RETRYING)
        self.assertEqual(task.retry_count, 2)
        self.assertEqual(retry_mock.call_args.kwargs["countdown"], 6)

    def test_temporary_failure_beyond_limit_becomes_failed(self):
        task = self.create_task(
            "retry-limit.txt",
            b"temporary failure",
            "txt",
            "text/plain",
        )
        task.retry_count = task.max_retries
        task.status = DocumentTask.Status.RETRYING
        task.save(update_fields=["retry_count", "status"])

        with patch("tasks.tasks.parse_document") as parse_mock:
            parse_mock.side_effect = TemporaryProcessingError("still unavailable")
            with patch.object(process_document_task, "retry") as retry_mock:
                with self.assertRaises(TemporaryProcessingError):
                    process_document_task(task.pk)

        task.refresh_from_db()
        self.assertEqual(task.status, DocumentTask.Status.FAILED)
        self.assertEqual(task.retry_count, task.max_retries)
        self.assertIsNotNone(task.finished_at)
        self.assertIn("超过最大重试次数", task.error_message)
        self.assertTrue(task.logs.filter(level=TaskLog.Level.ERROR).exists())
        retry_mock.assert_not_called()

    def test_task_detail_returns_safe_status_data(self):
        task = self.create_task(
            "notes.txt",
            b"detail response",
            "txt",
            "text/plain",
        )
        TaskResult.objects.create(task=task, full_text="must not leak")

        response = self.client.get(f"/api/tasks/{task.task_id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["task_id"], task.task_id)
        self.assertTrue(response.data["has_result"])
        self.assertEqual(response.data["retry_count"], 0)
        self.assertEqual(response.data["max_retries"], 2)
        self.assertNotIn("full_text", response.data)
        self.assertNotIn("file", response.data)
        self.assertNotIn("path", response.data)

    def test_missing_task_detail_returns_consistent_404(self):
        response = self.client.get("/api/tasks/TDOESNOTEXIST/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data["error"]["code"], "TASK_NOT_FOUND")
